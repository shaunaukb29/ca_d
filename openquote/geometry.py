"""Geometry extraction: STEP/STL -> numbers the pricing engine needs.

Kept deliberately separate from pricing so shops can change the math
without touching CAD-kernel code. CAD libraries are imported lazily, inside
functions, so importing this module is cheap and pricing never pulls them in.

Two entry points:
  analyze()           in-process. Use from scripts and tests.
  analyze_isolated()  runs the CAD kernel in a child process with a timeout and
                      a memory cap. Use this in any server that accepts files
                      from strangers: a malformed file can crash or hang the
                      kernel, and that must never take the web app down with it.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, asdict, field

# STL files carry no unit, so the user tells us. STEP files carry their own.
STL_UNITS = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "inch": 25.4}

# Adjacent triangles whose normals differ by less than this belong to one
# smooth surface (a cylinder wall, a sphere, a fillet), not many "faces".
_SMOOTH_ANGLE_DEG = 35.0


class GeometryError(ValueError):
    """A problem with the user's file, phrased so it can be shown to them."""


@dataclass
class PartGeometry:
    bbox_mm: tuple  # sorted largest -> smallest
    volume_mm3: float
    surface_area_mm2: float
    hole_count: int = 0
    face_count: int = 0
    body_count: int = 1
    setups: int = 1                # estimated machining setups (1 = one side only)
    source: str = "stl"            # "stl" or "step"
    volume_approximate: bool = False
    planar_area_mm2: float | None = None  # flat surfaces only; None = unknown (older callers)
    notes: list = field(default_factory=list)  # informational, shown to the user

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "PartGeometry":
        d = dict(d)
        d["bbox_mm"] = tuple(d["bbox_mm"])
        return cls(**d)


def analyze(data: bytes, filename: str, stl_unit: str = "mm") -> PartGeometry:
    ext = _ext(filename)
    if ext in (".step", ".stp"):
        return _analyze_step(data)
    return _analyze_stl(data, stl_unit)


def _ext(filename: str) -> str:
    ext = os.path.splitext(filename)[1].lower()
    if ext not in (".step", ".stp", ".stl"):
        raise GeometryError(f"Unsupported file type '{ext}'. Use .step, .stp or .stl.")
    return ext



# ------------------------------------------------- orientation and setups

def _tight_extents(mesh, exact_extents):
    """Stock is cut as a block aligned to the part, so a part that is merely
    rotated in the file must not be priced as a bigger block. Returns
    (sorted extents, 3x3 matrix whose rows are the part's axes, index of the
    thinnest axis). Keeps the plain bounding box unless a rotated one is
    clearly smaller.

    The rotation is fitted on at most ~2,000 extreme points (fitting on every
    vertex of a large mesh takes many seconds), then the extents are measured
    over all vertices, so the box always contains the whole part."""
    import numpy as np
    import trimesh

    ext = np.array(exact_extents, dtype=float)
    axes = np.eye(3)
    try:
        v = np.asarray(mesh.vertices)
        if len(v) > 2000:
            v = v[_extreme_points(v, np)]
        T, _ = trimesh.bounds.oriented_bounds(v)
        R = np.asarray(T)[:3, :3]
        proj = np.asarray(mesh.vertices) @ R.T
        obb = proj.max(axis=0) - proj.min(axis=0)
        if float(np.prod(obb)) < 0.97 * float(np.prod(ext)):
            axes, ext = R, obb
    except Exception:
        pass
    return sorted((float(x) for x in ext), reverse=True), axes, int(np.argmin(ext))


def _extreme_points(v, np, n_dirs=400, chunk=20000):
    """Indices of the vertices farthest along n_dirs random directions: a small
    subset with (nearly) the same convex hull. Chunked so memory stays small."""
    rng = np.random.default_rng(0)
    dirs = rng.normal(size=(n_dirs, 3))
    dirs /= np.linalg.norm(dirs, axis=1, keepdims=True)
    best_hi = np.full(n_dirs, -np.inf)
    best_lo = np.full(n_dirs, np.inf)
    idx_hi = np.zeros(n_dirs, dtype=int)
    idx_lo = np.zeros(n_dirs, dtype=int)
    for start in range(0, len(v), chunk):
        proj = v[start:start + chunk] @ dirs.T
        hi, lo = proj.argmax(axis=0), proj.argmin(axis=0)
        cols = np.arange(n_dirs)
        better = proj[hi, cols] > best_hi
        best_hi[better], idx_hi[better] = proj[hi, cols][better], hi[better] + start
        better = proj[lo, cols] < best_lo
        best_lo[better], idx_lo[better] = proj[lo, cols][better], lo[better] + start
    return np.union1d(idx_hi, idx_lo)


def _flat_face_mask(mesh, np, max_dev_deg=3.0):
    """True for triangles that belong to a genuinely flat surface. A coarse mesh
    of a cylinder has flat-looking facets, so locally flat is not enough: the whole
    smooth region the triangle belongs to must be flat."""
    import trimesh

    n = len(mesh.faces)
    adj = mesh.face_adjacency
    keep = adj[mesh.face_adjacency_angles < np.radians(_SMOOTH_ANGLE_DEG)] if len(adj) else adj
    labels = trimesh.graph.connected_component_labels(keep, node_count=n)
    k = int(labels.max()) + 1
    mean = np.zeros((k, 3))
    np.add.at(mean, labels, mesh.face_normals * mesh.area_faces[:, None])
    mean /= np.maximum(np.linalg.norm(mean, axis=1, keepdims=True), 1e-12)
    dev = np.einsum("ij,ij->i", mesh.face_normals, mean[labels])
    worst = np.full(k, 1.0)
    np.minimum.at(worst, labels, dev)
    return worst[labels] >= np.cos(np.radians(max_dev_deg))


def _estimate_setups(mesh, axes, z_idx, side_axes=0) -> int:
    """Rough count of machining setups for a 3-axis vise job.

    Z is the part's thinnest direction. Features on the top side (pocket floors,
    steps) need one setup and features on the underside another; a plain flat
    face on either side is assumed to be stock and needs none. Holes along other
    axes (known for STEP only) each need a further setup."""
    import numpy as np

    z = axes[z_idx]
    normals = mesh.face_normals
    areas = mesh.area_faces
    n = normals @ z
    h = mesh.triangles_center @ z
    lo, hi = float((mesh.vertices @ z).min()), float((mesh.vertices @ z).max())
    tol = max(0.02 * (hi - lo), 0.1)
    thr = 0.01 * float(areas.sum())
    flat = _flat_face_mask(mesh, np)
    top = areas[flat & (n > 0.95) & (h < hi - tol)].sum() > thr
    bottom = areas[flat & (n < -0.95) & (h > lo + tol)].sum() > thr
    return min(5, (2 if (top and bottom) else 1) + side_axes)

# --------------------------------------------------------------------- STL

def _analyze_stl(data: bytes, unit: str) -> PartGeometry:
    import io

    import numpy as np
    import trimesh

    if unit not in STL_UNITS:
        raise GeometryError(f"Unknown STL unit '{unit}'. Choose from: {', '.join(STL_UNITS)}.")
    try:
        mesh = trimesh.load(io.BytesIO(data), file_type="stl", force="mesh")
    except Exception as e:
        raise GeometryError("Couldn't read this STL file. It may be corrupt or truncated.") from e
    if mesh.is_empty or len(mesh.faces) == 0:
        raise GeometryError("STL file contains no geometry.")

    if unit != "mm":
        mesh.apply_scale(STL_UNITS[unit])

    notes = []
    volume_approximate = False
    if not mesh.is_watertight:
        # Try to close small gaps and fix flipped triangles before giving up.
        try:
            trimesh.repair.fix_normals(mesh)
            trimesh.repair.fill_holes(mesh)
        except Exception:
            pass
        if mesh.is_watertight:
            notes.append("The STL had small gaps that were automatically closed.")
        else:
            volume_approximate = True

    dims, axes, z_idx = _tight_extents(mesh, mesh.extents)
    if volume_approximate:
        volume = float(mesh.convex_hull.volume)
    else:
        volume = abs(float(mesh.volume))

    bodies = max(1, len(mesh.split(only_watertight=False)))

    holes = 0
    if not volume_approximate:
        # A closed surface of genus g has Euler characteristic 2 - 2g per body,
        # and genus counts through-holes.
        holes = max(0, int(round((2 * bodies - mesh.euler_number) / 2)))
        notes.append("STL: through-holes are estimated from the mesh topology. "
                     "Blind holes, pockets and threads are not detected. Upload STEP for more accuracy.")

    if unit == "mm" and (dims[0] < 5.0 or dims[0] > 2000.0):
        notes.append(f"This part measures {dims[0]:.1f} mm at its longest. "
                     "If that's wrong, change the STL units setting.")

    return PartGeometry(
        bbox_mm=tuple(dims),
        volume_mm3=volume,
        surface_area_mm2=float(mesh.area),
        planar_area_mm2=float(mesh.area_faces[_flat_face_mask(mesh, np)].sum()),
        hole_count=holes,
        face_count=_smooth_region_count(mesh, np, trimesh),
        body_count=bodies,
        setups=_estimate_setups(mesh, axes, z_idx),
        source="stl",
        volume_approximate=volume_approximate,
        notes=notes,
    )


def _smooth_region_count(mesh, np, trimesh) -> int:
    """Count distinct smooth surfaces, not triangles. A cylinder is a handful of
    regions whether it was exported with 32 or 3,200 segments."""
    n = len(mesh.faces)
    adj = mesh.face_adjacency
    if len(adj) == 0:
        return n
    keep = adj[mesh.face_adjacency_angles < np.radians(_SMOOTH_ANGLE_DEG)]
    labels = trimesh.graph.connected_component_labels(keep, node_count=n)
    return int(labels.max()) + 1


# -------------------------------------------------------------------- STEP

def _analyze_step(data: bytes) -> PartGeometry:
    if b"ISO-10303-21" not in data[:4096]:
        raise GeometryError("This doesn't look like a valid STEP file.")
    try:
        import cadquery as cq
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("STEP support needs cadquery: pip install cadquery") from e

    with tempfile.NamedTemporaryFile(suffix=".step", delete=False) as f:
        f.write(data)
        path = f.name
    try:
        try:
            wp = cq.importers.importStep(path)
        except Exception as e:
            raise GeometryError("Couldn't read this STEP file. It may be corrupt or use unsupported entities.") from e
    finally:
        os.unlink(path)

    shapes = [v for v in wp.vals() if isinstance(v, cq.Shape)]
    if not shapes:
        raise GeometryError("The STEP file contains no geometry.")
    shape = shapes[0] if len(shapes) == 1 else cq.Compound.makeCompound(shapes)

    solids = shape.Solids()
    if not solids:
        raise GeometryError("The STEP file has surfaces but no solid body. "
                            "Export the part as a solid and try again.")

    bb = shape.BoundingBox()
    faces = shape.Faces()
    hole_axes, unclassified = _count_holes(shape, faces)
    dims, setups, oriented = _step_orientation(shape, (bb.xlen, bb.ylen, bb.zlen), hole_axes)
    notes = []
    if not oriented:
        notes.append("Couldn't analyze the part's orientation, so size is measured along the file's axes "
                     "and a single setup is assumed. The price may be low.")
    if unclassified:
        notes.append(f"{unclassified} cylindrical surface(s) couldn't be classified, so the hole count may be low.")
    return PartGeometry(
        bbox_mm=tuple(float(d) for d in dims),
        volume_mm3=abs(sum(float(s.Volume()) for s in solids)),
        surface_area_mm2=float(shape.Area()),
        planar_area_mm2=float(sum(f.Area() for f in faces if f.geomType() == "PLANE")),
        hole_count=len(hole_axes),
        face_count=len(faces),
        body_count=len(solids),
        setups=setups,
        source="step",
        notes=notes,
    )


def _step_orientation(shape, exact_extents, hole_axes):
    """(tight extents, setup estimate) for a STEP shape, via a coarse tessellation.
    Any failure falls back to the exact bounding box and a single setup."""
    import numpy as np
    import trimesh

    try:
        verts, tris = shape.tessellate(0.5, 0.5)
        mesh = trimesh.Trimesh(np.array([v.toTuple() for v in verts]), np.array(tris), process=False)
        dims, axes, z_idx = _tight_extents(mesh, exact_extents)
        if not np.allclose(axes, np.eye(3)):
            # Rotated part: take exact extents from the B-rep in the part's own frame,
            # not from the coarse mesh (which would under-measure curved surfaces).
            import cadquery as cq
            from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
            from OCP.gp import gp_Trsf

            u, _, vt = np.linalg.svd(axes)           # clean up numerical noise
            R = u @ vt
            if np.linalg.det(R) < 0:                  # a rotation, never a mirror
                R[2] *= -1
            tr = gp_Trsf()
            tr.SetValues(*R[0], 0.0, *R[1], 0.0, *R[2], 0.0)
            moved = cq.Shape.cast(BRepBuilderAPI_Transform(shape.wrapped, tr, True).Shape())
            bb2 = moved.BoundingBox()
            dims = sorted((bb2.xlen, bb2.ylen, bb2.zlen), reverse=True)
        z = axes[z_idx]
        side = []
        for d, _ in hole_axes:
            if abs(float(np.dot(d, z))) < 0.95 and not any(abs(float(np.dot(d, e))) > 0.999 for e in side):
                side.append(d)
        return dims, _estimate_setups(mesh, axes, z_idx, len(side)), True
    except Exception:
        return sorted((float(x) for x in exact_extents), reverse=True), 1, False


def _count_holes(shape, faces):
    """Return (list of distinct hole axes, number of faces we couldn't classify).

    Several cylindrical faces on one axis (a counterbore, or a hole that a CAD
    exporter split into two half-cylinders) are one hole, not several."""
    import numpy as np

    axes, unclassified = [], 0
    for face in faces:
        if face.geomType() != "CYLINDER":
            continue
        try:
            axis = _hole_axis(shape, face, np)
        except Exception:
            unclassified += 1
            continue
        if axis is None:
            continue
        d, off = axis
        if not any(np.allclose(d, d2, atol=1e-4) and np.linalg.norm(off - off2) < 0.05
                   for d2, off2 in axes):
            axes.append((d, off))
    return axes, unclassified


def _hole_axis(shape, face, np):
    """If this cylindrical face is a hole wall, return its axis as
    (unit direction, offset of the axis line from the origin); else None.

    Heuristic: a hole's wall faces the axis, so a point 2.2 radii out along the
    face normal (pointing away from material, toward the axis) lands in material
    on the far side of the hole. A convex pin or boss has empty space there."""
    from OCP.BRepAdaptor import BRepAdaptor_Surface

    cyl = BRepAdaptor_Surface(face.wrapped).Cylinder()
    r = cyl.Radius()
    u0, u1, v0, v1 = face._uvBounds()
    p = face.positionAt((u0 + u1) / 2, (v0 + v1) / 2)
    n = face.normalAt(p)
    if not shape.isInside(p + n * (2.2 * r)):
        return None
    ax = cyl.Axis()
    d = np.array([ax.Direction().X(), ax.Direction().Y(), ax.Direction().Z()])
    loc = np.array([ax.Location().X(), ax.Location().Y(), ax.Location().Z()])
    for c in d:  # canonical sign so +d and -d compare equal
        if abs(c) > 1e-9:
            if c < 0:
                d = -d
            break
    return d, loc - np.dot(loc, d) * d


# ------------------------------------------------------- isolated execution

_SLOTS = threading.BoundedSemaphore(int(os.environ.get("OPENQUOTE_MAX_PARALLEL", "2")))


def analyze_isolated(data: bytes, filename: str, stl_unit: str = "mm",
                     timeout: float | None = None) -> PartGeometry:
    """Run analyze() in a child process so a crash, hang or memory blowup in the
    CAD kernel can't take down the caller. Raises GeometryError with a
    user-presentable message on any failure."""
    ext = _ext(filename)
    if stl_unit not in STL_UNITS:
        raise GeometryError(f"Unknown STL unit '{stl_unit}'.")
    timeout = timeout or float(os.environ.get("OPENQUOTE_ANALYZE_TIMEOUT", "60"))
    if not _SLOTS.acquire(timeout=timeout):
        raise GeometryError("The server is busy analyzing other files. Please try again in a minute.")
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = dict(os.environ)
        env["PYTHONPATH"] = root + os.pathsep + env.get("PYTHONPATH", "")
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "openquote.worker", ext, stl_unit],
                input=data, capture_output=True, timeout=timeout, env=env, cwd=root,
            )
        except subprocess.TimeoutExpired:
            raise GeometryError(f"Analyzing this file took longer than {timeout:g} s. "
                                "Try a simpler export or contact the shop for a manual quote.") from None
    finally:
        _SLOTS.release()
    try:
        out = json.loads(proc.stdout.decode("utf-8") or "{}")
    except ValueError:
        out = {}
    if "geometry" in out:
        return PartGeometry.from_dict(out["geometry"])
    if out.get("user_error"):
        raise GeometryError(out["user_error"])
    raise GeometryError("We couldn't process this file (the CAD reader failed on it). "
                        "Try re-exporting it, or contact the shop for a manual quote.")
