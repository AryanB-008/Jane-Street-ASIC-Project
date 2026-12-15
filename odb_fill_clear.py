# Keep post-route decap fillers off the signal routing on the cell layer.
#
# LibreLane's OpenROAD.FillInsertion runs after detailed routing and fills every
# empty site with DECAP_CELLS and FILL_CELLS without looking at the routing. With
# RT_MIN_LAYER Metal1 the router uses Metal1 inside empty sites; an IHP decap
# (sg13cmos5l_decap_4/_8) has Metal1 VDD/VSS fingers across most of its height, so
# every Metal1 wire through its sites is shorted to VPWR or VGND (one wire touching a
# VDD finger and a VSS finger shorts VPWR to VGND). Magic/Netgen LVS then sees one
# merged supply net and thousands of merged signals; OpenROAD's check_power_grid
# reports the same overlaps as PSM-0043 "Shorted shape" on Metal1.
#
# This step (Project.ClearFillers, run right after OpenROAD.FillInsertion) checks each
# filler that has cell-layer geometry beyond the row rails against every signal-net
# shape on that layer, grown by the layer's minimum spacing. A clashing filler is
# replaced, site span for site span, by the widest decap that is clear at each
# position, else by rail-only fill cells (FILL_CELLS: their Metal1 is the row rails
# that the PDN's followpin rails already cover). No decap is removed where it fits.
import collections
import fnmatch

import click
import odb
from reader import click_odb


def boxes_overlap(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class Grid:
    """bucketed boxes for overlap queries"""

    def __init__(self, cell):
        self.cell = cell
        self.b = collections.defaultdict(list)

    def add(self, box):
        c = self.cell
        for gx in range(box[0] // c, box[2] // c + 1):
            for gy in range(box[1] // c, box[3] // c + 1):
                self.b[(gx, gy)].append(box)

    def hits(self, box):
        c = self.cell
        for gx in range(box[0] // c, box[2] // c + 1):
            for gy in range(box[1] // c, box[3] // c + 1):
                for o in self.b.get((gx, gy), ()):
                    if boxes_overlap(box, o):
                        return True
        return False


def master_boxes(master, layer):
    """(box, is_rail) of a master's shapes on `layer` in master coordinates"""
    out = []
    h = master.getHeight()
    for mt in master.getMTerms():
        for mp in mt.getMPins():
            for g in mp.getGeometry():
                if g.getTechLayer() is not None and g.getTechLayer().getName() == layer.getName():
                    out.append((g.xMin(), g.yMin(), g.xMax(), g.yMax()))
    for g in master.getObstructions():
        if g.getTechLayer() is not None and g.getTechLayer().getName() == layer.getName():
            out.append((g.xMin(), g.yMin(), g.xMax(), g.yMax()))
    # rails: full-width shapes centred on y=0 or y=height
    rails = [b for b in out if b[0] <= 0 and b[2] >= master.getWidth() and (b[1] < 0 < b[3] or b[1] < h < b[3])]
    inner = [b for b in out if b not in rails]
    return inner


def placed_boxes(inst_x, inst_y, orient, master, boxes):
    """master-coordinate boxes placed at (inst_x, inst_y) (lower-left of the placed cell)"""
    w, h = master.getWidth(), master.getHeight()
    fx = orient in ("MY", "R180")   # FN, S
    fy = orient in ("MX", "R180")   # FS, S
    if orient not in ("R0", "MX", "MY", "R180"):
        raise click.ClickException(f"unexpected row orientation {orient}")
    out = []
    for b in boxes:
        x0, x1 = (w - b[2], w - b[0]) if fx else (b[0], b[2])
        y0, y1 = (h - b[3], h - b[1]) if fy else (b[1], b[3])
        out.append((x0 + inst_x, y0 + inst_y, x1 + inst_x, y1 + inst_y))
    return out


@click.command()
@click.option("--layer", default="Metal1", help="Cell layer the router may use inside empty sites")
@click.option("--decap", "decaps", multiple=True, help="Decap master names or patterns (DECAP_CELLS, e.g. sg13cmos5l_decap_*); widest first is tried")
@click.option("--fill", "fills", multiple=True, help="Fill master names or patterns (FILL_CELLS); the rail-only ones refill where no decap fits")
@click_odb
def clear(reader, layer, decaps, fills):
    block = reader.block
    db = reader.db
    lay = reader.tech.findLayer(layer)
    spacing = lay.getSpacing()
    all_masters = {m.getName(): m for lib in db.getLibs() for m in lib.getMasters()}

    def expand(patterns):
        names = sorted({n for p in patterns for n in all_masters if fnmatch.fnmatchcase(n, p.strip("'"))})
        if not names:
            raise click.ClickException(f"no master matches {list(patterns)}")
        return names

    decaps, fills = expand(decaps), expand(fills)
    masters = {n: all_masters[n] for n in decaps + fills}
    # rail-only fills need no check; anything with inner geometry is checked like a decap
    decaps = decaps + [n for n in fills if master_boxes(masters[n], lay)]
    fills = [n for n in fills if n not in decaps]
    if not fills:
        raise click.ClickException("no rail-only fill master to refill with")
    inner = {name: master_boxes(masters[name], lay) for name in decaps}
    decaps = sorted(decaps, key=lambda n: -masters[n].getWidth())
    fills = sorted(fills, key=lambda n: -masters[n].getWidth())
    site_w = min(masters[n].getWidth() for n in fills)

    # signal shapes on the layer (wires, via enclosures), grown by the minimum spacing
    grid = Grid(10 * block.getDefUnits())
    nsig = 0
    for net in block.getNets():
        if net.getSigType() in ("POWER", "GROUND") or net.isSpecial():
            continue
        wire = net.getWire()
        if wire is None:
            continue
        it = odb.dbWirePathItr()
        it.begin(wire)
        path = odb.dbWirePath()
        ps = odb.dbWirePathShape()
        while it.getNextPath(path):
            while it.getNextShape(ps):
                s = ps.shape
                if s.isVia():
                    v = s.getTechVia() or s.getVia()
                    px, py = s.getViaXY()
                    rects = [(vb.xMin() + px, vb.yMin() + py, vb.xMax() + px, vb.yMax() + py)
                             for vb in v.getBoxes()
                             if vb.getTechLayer() is not None and vb.getTechLayer().getName() == layer]
                else:
                    if s.getTechLayer() is None or s.getTechLayer().getName() != layer:
                        continue
                    rects = [(s.xMin(), s.yMin(), s.xMax(), s.yMax())]
                for r in rects:
                    grid.add((r[0] - spacing, r[1] - spacing, r[2] + spacing, r[3] + spacing))
                    nsig += 1
    print(f"[INFO] {nsig} signal shapes on {layer} (grown by {spacing / block.getDefUnits()} um)")

    def clashes(name, x, y, orient):
        return any(grid.hits(b) for b in placed_boxes(x, y, orient, masters[name], inner[name]))

    checked = replaced = kept_smaller = 0
    counts = collections.Counter()
    serial = 0
    for inst in list(block.getInsts()):
        mname = inst.getMaster().getName()
        if mname not in inner:
            continue
        checked += 1
        x, y = inst.getLocation()
        orient = inst.getOrient()
        if not clashes(mname, x, y, orient):
            continue
        width = inst.getMaster().getWidth()
        conns = {it.getMTerm().getName(): it.getNet() for it in inst.getITerms() if it.getNet() is not None}
        status = inst.getPlacementStatus()
        name = inst.getName()
        odb.dbInst_destroy(inst)
        replaced += 1
        pos = x
        end = x + width
        while pos < end:
            pick = None
            for d in decaps:
                if pos + masters[d].getWidth() <= end and not clashes(d, pos, y, orient):
                    pick = d
                    break
            if pick is None:
                for f in fills:
                    if pos + masters[f].getWidth() <= end:
                        pick = f
                        break
            if pick is None:
                raise click.ClickException(f"cannot refill {name} at x={pos} (span left {end - pos}, site {site_w})")
            if pick in inner:
                kept_smaller += 1
            serial += 1
            ni = odb.dbInst_create(block, masters[pick], f"{name}_cf{serial}")
            ni.setOrient(orient)
            ni.setLocation(pos, y)
            ni.setPlacementStatus(status)
            ni.setSourceType("DIST")
            for itm in ni.getITerms():
                n = conns.get(itm.getMTerm().getName())
                if n is not None:
                    itm.connect(n)
            counts[pick] += 1
            pos += masters[pick].getWidth()
    print(f"[INFO] {checked} decap fillers checked, {replaced} clashed with {layer} routing and were refilled: "
          + ", ".join(f"{k} x{v}" for k, v in sorted(counts.items())))
    # verify
    left = 0
    for inst in block.getInsts():
        mname = inst.getMaster().getName()
        if mname in inner:
            x, y = inst.getLocation()
            if clashes(mname, x, y, inst.getOrient()):
                left += 1
    if left:
        raise click.ClickException(f"{left} decap fillers still clash with {layer} routing")
    print("[INFO] no decap filler clashes with signal routing")


if __name__ == "__main__":
    clear()
