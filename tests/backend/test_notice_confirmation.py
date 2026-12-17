from uuid import uuid4
import pytest
from apps.deskpet.backend import storage


def test_reparse_same_notice_requires_duplicate_choice(tmp_path):
    db = storage.get_connection(tmp_path/'test.db')
    storage.init_schema(db)
    item = ('提交紫纸票据', None, None)
    def confirm(uid='a', items=None, policy='ask', key='1'):
        return storage.confirm_notice(db, uid, items=items or [item], confirmation_id=key,
                                      notice_digest='0'*64, duplicate_policy=policy)

    created, duplicates = confirm()
    assert len(created) == 1 and not duplicates
    assert confirm()[0] == created
    with pytest.raises(storage.ConfirmationConflict):
        confirm(items=[('不同内容', None, None)])
    assert confirm(key='2') == ([], created)
    assert confirm('b')[0]
    mixed = [item, ('提交蓝纸', None, None)]
    assert confirm(items=mixed, key='3') == ([], created)
    assert len(confirm(items=mixed, policy='skip', key='3')[0]) == 1
    assert len(confirm(key='4', policy='create')[0]) == 1
    assert len(storage.list_todos(db, 'a')) == 3
    db.close()

def test_concurrent_reworded_confirmation(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    path = tmp_path / "parallel.db"
    db = storage.get_connection(path)
    storage.init_schema(db)
    db.close()

    def save(title):
        db = storage.get_connection(path)
        try:
            return storage.confirm_notice(db, 'a', items=[(title,None,None)],
                                          confirmation_id=str(uuid4()), notice_digest='9'*64)
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(save, ['将两份海报上传到共享盘', '上传两份海报到共享盘', '把两份海报上传到共享盘']))
    assert sum(len(created) for created, _ in rows) == 1
    assert sum(len(duplicates) for _, duplicates in rows) == 2
    assert save("把两份海报上传到备用盘")[0]
