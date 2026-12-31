import json
from pathlib import Path


VERSION = '1.0.8'
TREASURE_SOURCES = (
    'wechat_treasure.py', 'treasure_tab.py', 'treasure/__init__.py',
    'treasure/inventory.py', 'treasure/pipeline.py', 'treasure/solver.py',
    'treasure/viewport.py', 'treasure/vision.py',
)


def treasure_resources(root):
    """Only include templates used by the recognizer, never local captures or logs."""
    folder = root / 'treasure'
    catalog = json.loads((folder / 'catalog.json').read_text(encoding='utf-8'))
    records = json.loads((folder / 'fragments.json').read_text(encoding='utf-8'))
    inventory_names = ['inventory-console.png', 'inventory-cola.png',
                       'inventory-trumpet-native-top.png', 'inventory-trumpet-native-bottom.png']
    inventory_names += [f'inventory-ref-{item["id"]}.png' for item in catalog['items']]
    stage_names = [f'stage-{n}.png' for n in (3, 4, 5, 6, 9)]
    fragments = [record['file'] for record in records]
    names = inventory_names + stage_names + fragments
    if not fragments or len(set(names)) != len(names):
        raise ValueError('Empty or duplicate treasure template list')
    for name in names:
        if Path(name).name != name or not name.endswith('.png'):
            raise ValueError(f'Invalid treasure template: {name}')
    files = [Path('treasure') / name for name in ('catalog.json', 'fragments.json', 'REFERENCE_NOTICE.md')] + [
        Path('treasure/templates') / name for name in sorted(names)]
    for path in files:
        if not (root / path).is_file():
            raise FileNotFoundError(path)
    return files


def check_treasure(root):
    import zipfile
    from treasure import inventory, vision
    with zipfile.ZipFile(root / 'sources.zip') as z:
        missing = set(TREASURE_SOURCES) - set(z.namelist())
        if missing:
            raise ValueError(f'Missing treasure sources: {sorted(missing)}')
    manifest = (root / 'resources.txt').read_text(encoding='utf-8').splitlines()
    expected = {path.as_posix() for path in treasure_resources(root)}
    listed = {name for name in manifest if name.startswith('treasure/')}
    if listed != expected:
        raise ValueError(f'Treasure resource mismatch: {sorted(expected ^ listed)}')
    names = [name for name, _, _ in inventory.inventory_templates()]
    names.extend(Path(name).name for name in expected if name.startswith('treasure/templates/stage-'))
    for name in names:
        if inventory.load_gray(name) is None:
            raise ValueError(f'Unreadable treasure template: {name}')
    fragments = vision.fragment_templates()
    if not fragments or any(image.shape != (48, 48, 3) for image, _ in fragments):
        raise ValueError('Invalid treasure fragments')


def check(app):
    import engine, fishing_adb, wechat_hunt, wechat_tasks, wechat_lineups as w
    import zipfile,traceback
    from third_party.gold_local import vision
    result=engine.DATA/'check.txt'
    try:
        app.root.update()
        app.about()
        app.root.update()
        labels = [app.tabs.tab(tab, 'text') for tab in app.tabs.tabs()]
        assert len(labels) == 6 and any('寻宝' in title for title in labels), labels
        check_treasure(engine.ROOT)
        assert w.guides((37,11)) and w.family_by_sprite()
        assert wechat_hunt.template('lock').size
        assert wechat_tasks.template('battle',1).size
        vision.matches(w.np.zeros((622,356,3),w.np.uint8),'gold_applied',(0,0,356,622))
        fishing_adb.components()[2](fishing_adb.SOURCE/'assets/templates')
        assert not list(engine.ROOT.rglob('*.ps1'))
        assert list(w.BUNDLED_LAYOUTS.glob('board-*.npz'))
        with zipfile.ZipFile(engine.ROOT/'sources.zip') as z:
            assert z.testzip() is None and 'app.py' in z.namelist()
        for asset in (engine.ROOT/'resources.txt').read_text(encoding='utf-8').splitlines():
            assert (engine.ROOT/asset).exists(),asset
        portraits=w.Portraits(w.ROOT)
        portraits.load(w.family_by_sprite(),cached_only=True)
        assert w._sprite_faces('phosflare',False) and w._sprite_faces('morphanessa',True)
        ocr=w.OfflineOcr()
        try:
            from PIL import Image
            import local_ocr
            label=wechat_hunt.template('wx200')
            local_ocr.read_text(w.cv2.resize(label,(64,48)))
            assert '200' in local_ocr.read_text(label)
            test=w.np.full((90,250,3),255,w.np.uint8)
            w.cv2.putText(test,'37-25',(20,57),w.cv2.FONT_HERSHEY_SIMPLEX,1.4,(0,0,0),2)
            assert ocr.read([('en-US',test)])[0]=='37-25'
            assert any(row['text']=='37-25' for row in engine.ocr(Image.fromarray(test)))
        finally:ocr.close()
        result.write_text('OK',encoding='utf-8')
    except Exception:
        result.write_text(traceback.format_exc(),encoding='utf-8')
