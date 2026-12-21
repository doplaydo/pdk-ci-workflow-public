"""Example layer map for the v3-generation hook tests."""

import gdsfactory as gf
from gdsfactory.technology import LayerLevel, LayerMap, LayerStack

LAYER = LayerMap(
    __name__,
    WG_COR=(37, 4),
    WG_CLD=(37, 5),
    M1_DRW=(41, 0),
)

LAYER_STACK = LayerStack(
    layers={
        "core": LayerLevel(
            layer=LAYER.WG_COR,
            thickness=0.220,
            zmin=0.0,
            material="si",
            mesh_order=2,
        ),
        "clad": LayerLevel(
            layer=LAYER.WG_CLD,
            thickness=1.5,
            zmin=-1.5,
            material="sio2",
            mesh_order=1,
        ),
    }
)

CONNECTIVITY: list[tuple[str, str, str]] = []
