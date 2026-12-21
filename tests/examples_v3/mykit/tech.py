"""Example technology for the v3-generation hook tests."""

import gdsfactory as gf

from mykit.layers import CONNECTIVITY, LAYER

cross_sections: dict[str, gf.CrossSection] = {}

PORT_CROSS_SECTIONS = {LAYER.WG_COR: "strip"}

TECH = gf.Technology(
    name="mykit.cband",
    layers=LAYER,
    routing_strategies={"route_bundle": "mykit.routing.route_bundle"},
    port_cross_sections=PORT_CROSS_SECTIONS,
    connectivity=tuple(CONNECTIVITY),
)
