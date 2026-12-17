
import klayout.db as db, sys, json
ly = db.Layout(); ly.read(sys.argv[1]); out_dir = sys.argv[2]; top = ly.cell('pt_chip_top'); seen = {}
for i in top.each_inst():
    c = i.cell
    low = c.name.lower()
    if c.name in seen or c.name.startswith('pt_top_wiring') or 'fill_cell' in low or low.endswith('_fill'): continue
    seen[c.name] = 1
    o = db.SaveLayoutOptions(); o.add_cell(c.cell_index())
    ly.write('%s/split/%s.gds' % (out_dir, c.name.replace('$', '_D_')), o)
# shapes drawn directly in the top cell are not a block: listed
json.dump(sorted(seen), open('%s/cells.json' % out_dir, 'w'))
