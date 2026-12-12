from pathlib import Path

root = Path(SPECPATH)
engine = Analysis([str(root / 'model_cli.py')])
desktop = Analysis([str(root / 'model_desktop.py')])

engine_exe = EXE(PYZ(engine.pure), engine.scripts, [], exclude_binaries=True,
                 name='AstroRestoreModels', console=True)
desktop_exe = EXE(PYZ(desktop.pure), desktop.scripts, [], exclude_binaries=True,
                  name='AstroRestore', console=False)

bundle = COLLECT(engine_exe, desktop_exe, engine.binaries, engine.datas, desktop.binaries, desktop.datas,
                 name='AstroRestoreModels')
