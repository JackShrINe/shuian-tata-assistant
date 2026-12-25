def check(app):
    import engine, fishing_adb, wechat_hunt, wechat_tasks, wechat_lineups as w
    import zipfile,traceback
    from third_party.gold_local import vision
    result=engine.DATA/'check.txt'
    try:
        app.root.update()
        app.about()
        app.root.update()
        assert len(app.tabs.tabs())>=5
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
        ocr=w.OfflineOcr()
        try:
            from PIL import Image
            import local_ocr
            label=wechat_hunt.template('wx200')
            assert '200' in local_ocr.read_text(label)
            test=w.np.full((90,250,3),255,w.np.uint8)
            w.cv2.putText(test,'37-25',(20,57),w.cv2.FONT_HERSHEY_SIMPLEX,1.4,(0,0,0),2)
            assert ocr.read([('en-US',test)])[0]=='37-25'
            assert any(row['text']=='37-25' for row in engine.ocr(Image.fromarray(test)))
        finally:ocr.close()
        result.write_text('OK',encoding='utf-8')
    except Exception:
        result.write_text(traceback.format_exc(),encoding='utf-8')
