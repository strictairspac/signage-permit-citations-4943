from unittest import TestCase
from app.domain.contracts import POLICY,RECORDS,DEMOS
from app.domain.engine import evaluate
from app.domain.workflow import apply

CTX={'actor':'demo-viewer','role':'viewer','generation':1,'revision':1}
QUERY=DEMOS[0][0]


class PermitTests(TestCase):
    def query(self,body=QUERY,records=RECORDS,context=CTX):
        return evaluate(body,records,POLICY,context)

    def test_quote_has_exact_approved_text_and_revision(self):
        result=self.query()
        self.assertEqual(result['items'][0]['quotation'],RECORDS[0]['body'])
        self.assertIn('MK-07 §4.2 r2',result['answer'])

    def test_revoked_source_is_removed_from_fresh_queries(self):
        update=apply('revoke_packet',{'id':'SG-51','revision':2,'reason':'Signature obsolete'},RECORDS,POLICY,CTX)['changes'][0]
        result=self.query(records=[update,*RECORDS[1:]])
        self.assertEqual(result['items'][0]['id'],'SG-52')
        self.assertNotIn(RECORDS[0]['body'],result['answer'])

    def test_followup_rechecks_invalidation(self):
        anchor=self.query()['anchor']
        follow={**QUERY,'text':'more detail','previous':anchor}
        self.assertEqual(self.query(follow)['items'][0]['id'],'SG-51')
        result=self.query(follow,records=[{**RECORDS[0],'state':'revoked'},*RECORDS[1:]])
        self.assertEqual(result['status'],'citation_invalidated')
        self.assertEqual(result['items'],[])

    def test_followup_cannot_change_actor_or_scope(self):
        anchor=self.query()['anchor']
        result=self.query({**QUERY,'previous':anchor},context={**CTX,'actor':'different'})
        self.assertEqual(result['status'],'citation_invalidated')
        self.assertEqual(self.query({**QUERY,'zone':'river','previous':anchor})['items'],[])

    def test_viewer_cannot_read_approved_editor_only_source(self):
        rows=[{**RECORDS[0],'roles':['editor']},*RECORDS[1:]]
        self.assertEqual(self.query(records=rows)['items'][0]['id'],'SG-52')
        self.assertEqual(self.query(records=rows,context={**CTX,'role':'editor'})['items'][0]['id'],'SG-51')

    def test_draft_excluded_even_when_editor_can_read(self):
        result=self.query(context={**CTX,'role':'editor'})
        self.assertNotIn('SG-53',[item['id'] for item in result['items']])

    def test_expired_source_refused_at_end_date(self):
        self.assertEqual(self.query({**QUERY,'as_of':20251231})['items'],[])

    def test_synonym_retrieves_approved_clearance(self):
        self.assertEqual(self.query({**QUERY,'text':'overhang walkway'})['items'][0]['matched_terms'],['clearance','projection'])

    def test_bad_date_and_overlay_rejected(self):
        for patch in ({'as_of':20250230},{'overlay':True}):
            with self.subTest(patch=patch),self.assertRaises(ValueError):
                self.query({**QUERY,**patch})

    def test_revision_approval_invalidates_old_anchor(self):
        anchor=self.query()['anchor']
        payload={'id':'SG-51','revision':2,'signature':'SIGN-20','from_date':20250101,'to_date':20251231,
                 'topics':['projection','clearance'],'body':'Updated clearance receipt needed.','roles':['viewer']}
        updated=apply('approve_revision',payload,RECORDS,POLICY,CTX)['changes'][0]
        rows=[updated,*RECORDS[1:]]
        self.assertEqual(self.query({**QUERY,'previous':anchor},records=rows)['status'],'citation_invalidated')
        self.assertIn('Updated clearance receipt needed.',self.query(records=rows)['answer'])
