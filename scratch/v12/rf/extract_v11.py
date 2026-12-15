import pya, hashlib, json
from pathlib import Path

v11_path = '/var/folders/0h/l9gwswj97wb82mh27zyw305r0000gn/T/svalbard-v11-PrNYE8/pt_rf-v11/pt_chip_top.gds'
print("Reading V11 pt_chip_top.gds...")
chip = pya.Layout()
chip.read(v11_path)
print("Top cell:", chip.top_cell().name, "dbbox:", chip.top_cell().dbbox())

targets = {
    'pt_lo_ext': 'projects/programmable_transceiver_platform/analog/timing/generated/lo_ext.gds',
    'pt_rxmix_i': 'projects/programmable_transceiver_platform/analog/rf_rx/generated/rxmix_i.gds',
    'pt_rxmix_q': 'projects/programmable_transceiver_platform/analog/rf_rx/generated/rxmix_q.gds',
    'pt_bbfilter_i': 'projects/programmable_transceiver_platform/analog/rf_rx/generated/bbfilter_i.gds',
    'pt_bbfilter_q': 'projects/programmable_transceiver_platform/analog/rf_rx/generated/bbfilter_q.gds',
    'pt_lo_txbuf': 'projects/programmable_transceiver_platform/analog/timing/generated/lo_txbuf.gds',
}

def reg(lay, c):
    r = {}
    for li in lay.layer_indexes():
        info = lay.get_info(li)
        g = pya.Region(c.begin_shapes_rec(li))
        g.merge()
        if not g.is_empty():
            r[(info.layer, info.datatype)] = g
    return r

out_dir = Path(scratch) / 'v11_macros'
out_dir.mkdir(parents=True, exist_ok=True)

for cell_name, pub_rel in targets.items():
    c = chip.cell(cell_name)
    if c is None:
        print("MISSING in chip:", cell_name)
        continue
    sub = pya.Layout()
    sub.dbu = chip.dbu
    dst = sub.create_cell(cell_name)
    dst.copy_tree(c)
    out_gds = out_dir / f'{cell_name}.v11.gds'
    sub.write(str(out_gds))
    sha = hashlib.sha256(out_gds.read_bytes()).hexdigest()

    pub = pya.Layout()
    pub.read(pub_rel)
    pc = pub.cell(cell_name)
    rc = reg(chip, c)
    rp = reg(pub, pc)
    diff_layers = []
    for k in sorted(set(rc) | set(rp)):
        x = rc.get(k, pya.Region()) ^ rp.get(k, pya.Region())
        if not x.is_empty():
            diff_layers.append((k, round(x.area() * (chip.dbu ** 2), 6)))
    print(json.dumps({
        'cell': cell_name,
        'v11_dbbox': str(c.dbbox()),
        'pub_dbbox': str(pc.dbbox()),
        'v11_sub_sha256': sha,
        'pub_sha256': hashlib.sha256(Path(pub_rel).read_bytes()).hexdigest(),
        'xor_diff_layers': diff_layers,
        'child_cells': [chip.cell(ci).name for ci in c.each_child_cell()]
    }))
