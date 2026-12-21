"""Example cell: a module-level factory, not a registry entry."""

import gdsfactory as gf

from mykit.layers import LAYER


@gf.cell
def straight(length: float = 10.0, width: float = 0.5) -> gf.Component:
    """A straight waveguide.

    Args:
        length: length in um.
        width: width in um.
    """
    return gf.components.straight(
        length=length, width=width, layer=LAYER.WG_COR
    )
