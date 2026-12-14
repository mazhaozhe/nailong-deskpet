from apps.deskpet.backend.notice_document_service import PageCache
from apps.deskpet.backend.notice_documents import DocumentPage


def test_only_complete_clean_pages_are_reusable():
    cache = PageCache()
    page = DocumentPage('1','请提交报告')
    key = ('alice','.pdf','abc')
    cache.put(key, [page], 2)
    assert cache.get(key) is None
    cache.put(key, [DocumentPage('1','',warnings=('error',))],1)
    assert cache.get(key) is None
    cache.put(key,[page],1)
    assert cache.get(key) == (page,)
    assert cache.get(('bob','.pdf','abc')) is None
    assert cache.get(('alice','.pdf','abd')) is None
    assert cache.get(('alice','.docx','abc')) is None
    cache.ttl = 0
    assert cache.get(key) is None


def test_pdf_standalone_date_needs_adjacent_unambiguous_request():
    from apps.deskpet.backend.notice_document_agent import DocumentCandidate
    from apps.deskpet.backend.notice_document_service import _link_neighbors

    def block(i, text):
        return DocumentCandidate(str(i), text, 'other', f'第 {i} 页', text)

    task = block(5,'Submit archive D')
    for position,detail,ok in [(6,'Deadline: 2027-06-08 15:30',True),
                               (6,'截止：2027-06-08 15:30',True),
                               (7,'Deadline: 2027-06-08 15:30',False),
                               (6,'Workshop deadline: 2027-06-08 15:30',False)]:
        candidates = [task]
        _link_neighbors([task,block(position,detail)],candidates)
        assert bool(candidates[0].deadline) == ok
        assert len(candidates) == 1 + int(ok)
    other = block(5, 'Submit archive B')
    candidates = [task,other]
    _link_neighbors([task,block(6,'Deadline: 2027-06-08 15:30')],candidates)
    assert not any(c.deadline for c in candidates)
