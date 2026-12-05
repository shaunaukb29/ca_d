import io
import os
import tempfile

import cadquery as cq
import trimesh


def stl_bytes(mesh) -> bytes:
    buf = io.BytesIO()
    mesh.export(buf, file_type="stl")
    return buf.getvalue()


def box_stl(extents=(50, 30, 10)) -> bytes:
    return stl_bytes(trimesh.creation.box(extents=extents))


def _export(wp, suffix) -> bytes:
    path = tempfile.mktemp(suffix=suffix)
    try:
        cq.exporters.export(wp, path)
        with open(path, "rb") as f:
            return f.read()
    finally:
        if os.path.exists(path):
            os.unlink(path)


def step_bytes(wp) -> bytes:
    return _export(wp, ".step")


def cq_stl_bytes(wp) -> bytes:
    return _export(wp, ".stl")


def plate_with_holes(n_corner_holes=4):
    return (cq.Workplane("XY").box(80, 50, 20).faces(">Z").workplane()
            .rect(40, 20, forConstruction=True).vertices().hole(6))
