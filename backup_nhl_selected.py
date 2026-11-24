"""Recovery-test a compact selected-NHL-model bundle without deleting full backups."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import tarfile
import tempfile

import joblib
import numpy as np

from operations import safe_path, backup_bytes
from update_data import PROJECT_DIR, atomic_json


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    root = PROJECT_DIR
    config = json.loads((root/'data/goals/fixed-pair.json').read_bytes())
    parent = root/'data/backups'
    used = backup_bytes(parent)
    model_folder = safe_path(root, config['model']).parent
    files = set(root.glob('*.py'))
    files.update(p for p in model_folder.rglob('*') if p.is_file())
    files.update((root/'data/goals').glob('*.json'))
    files.update((root/'data/goals').glob('*.sha256'))
    files.add(root/'web/fixed-goals.js')
    database = root/'data/goals/predictions.sqlite3'
    # Reserve for the snapshot, restoration and archive even before compression.
    size = sum(p.stat().st_size for p in files) + database.stat().st_size
    if used + 3*size + 1_000_000 > 10_000_000_000:
        raise RuntimeError('Insufficient backup budget; existing backups left untouched.')
    with tempfile.TemporaryDirectory(prefix='nhl-fixed-recovery-') as temporary:
        temporary = Path(temporary)
        staged = temporary/'snapshot';staged.mkdir()
        for source in files:
            target = safe_path(staged, source.relative_to(root))
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        target = staged/database.relative_to(root)
        target.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect('file:'+str(database)+'?mode=ro',uri=True) as source_db, sqlite3.connect(target) as target_db:
            source_db.backup(target_db)
            assert target_db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        fileset = {p.relative_to(staged).as_posix():digest(p) for p in staged.rglob('*') if p.is_file()}
        manifest = {'scope':'Selected NHL model, goal ledger and application source; supplements existing full backups.',
                    'created_at':datetime.now(timezone.utc).isoformat(), 'files':fileset, 'release':config['release']}
        atomic_json(manifest, staged/'selected-backup.json')
        archive = temporary/'selected.tar.gz'
        with tarfile.open(archive,'w:gz') as bundle:
            for path in staged.rglob('*'):
                if path.is_file():bundle.add(path,arcname=path.relative_to(staged).as_posix(),recursive=False)
        restored = temporary/'restored';restored.mkdir()
        with tarfile.open(archive,'r:gz') as bundle:
            for member in bundle:
                if not member.isfile():raise ValueError('Unexpected recovery member.')
                path = safe_path(restored, member.name);path.parent.mkdir(parents=True,exist_ok=True)
                with bundle.extractfile(member) as incoming, path.open('wb') as output:
                    shutil.copyfileobj(incoming,output)
        for name, expected in fileset.items():assert digest(safe_path(restored,name)) == expected
        recovered = json.loads((restored/'data/goals/fixed-pair.json').read_bytes())
        assert digest(restored/'data/goals/fixed-pair.json') == (restored/'data/goals/fixed-pair.json.sha256').read_text().strip()
        recovered_model = safe_path(restored,recovered['model'])
        assert digest(recovered_model) == recovered['model_sha256']
        model = joblib.load(recovered_model)
        original_model = joblib.load(safe_path(root,config['model']))
        values = np.full((1,len(model['columns'])),3.)
        np.testing.assert_allclose(model['weighted_poisson'].predict(values),original_model['weighted_poisson'].predict(values))
        for name, expected in recovered['code_sha256'].items():assert digest(restored/name) == expected
        with sqlite3.connect('file:'+str(restored/database.relative_to(root))+'?mode=ro',uri=True) as db:
            assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            statuses = db.execute('SELECT status,count(*) FROM fixed_pair_picks WHERE release=? GROUP BY status',(config['release'],)).fetchall()
        final = parent/('fixed-pair-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'.tar.gz')
        assert used + archive.stat().st_size < 10_000_000_000
        shutil.copyfile(archive,final);final.chmod(0o600)
        assert digest(final) == digest(archive)
        result={'status':'ok','archive':str(final),'archive_sha256':digest(final),'archive_bytes':final.stat().st_size,
                'total_backup_bytes':used+final.stat().st_size,'recovery_verified':True,'fixed_model_predictions_match':True,
                'recovered_statuses':statuses,'release':config['release'],'files_verified':len(fileset)}
        atomic_json(result,root/'data/operations/nhl-remaining-20261118/selected-model-recovery.json')
        print(json.dumps(result,indent=2))


if __name__ == '__main__':main()
