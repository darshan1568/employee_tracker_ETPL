import os,tempfile,unittest
os.environ.update(DATA_DIR=tempfile.mkdtemp(),ADMIN_PASSWORD='test-admin')
import app as A
LOG=b"""No\tTMNo\tEnNo\tName\tGMNo\tMode\tIn/Out\n1\t1\t00010002\tPraveen K  M\t1\tFACE\tDutyOff\t0\t0\t2026-05-06 13:53:15
2\t1\t00010030\t Shivanagouda M Patil\t1\tFACE\tDutyOn\t0\t0\t2026-05-08 09:53:53
3\t1\t00010030\t Shivanagouda M Patil\t1\tFACE\tDutyOff\t0\t0\t2026-05-08 18:30:38"""
class T(unittest.TestCase):
    def test_flow(self):
        c=A.app.test_client()
        def post(url,**d):
            with c.session_transaction() as s: d['csrf']=s.get('csrf')
            return c.post(url,data=d,follow_redirects=True)
        c.get('/login'); post('/login',user='admin',password='test-admin')
        with A.app.app_context():
            self.assertIn('2 punches added',A.import_log(LOG))
            self.assertIn('2 duplicates',A.import_log(LOG))
            rows,total=A.month_report('00010030','2026-05')
            self.assertEqual(rows[7][5],'Present')
        for u in ['/','/attendance?month=2026-05','/attendance?csv=1','/leaves','/calendar','/admin/employees','/admin/punches','/admin/holidays','/admin/events']:
            self.assertEqual(c.get(u).status_code,200,u)
        post('/admin/employees',emp_id='E9',name='Test',active='1',password='password9')
        with A.app.app_context():
            rid=A.q("select id from employees where emp_id='E9'")[0]['id']
        with c.session_transaction() as s: csrf=s.get('csrf')
        cred=c.post(f'/admin/employees/{rid}/credentials',data={'csrf':csrf})
        self.assertEqual(cred.status_code,200)
        j=cred.get_json()
        self.assertTrue(j['ok'])
        self.assertEqual(j['emp_id'],'E9')
        self.assertGreaterEqual(len(j['password']),8)
        self.assertIn(j['password'],j['message'])
        # Confirm login works with the generated temporary password
        post('/logout'); c.get('/login'); post('/login',user='E9',password=j['password'])
        self.assertIn(b'Punched in',post('/punch',kind='DutyOn',lat='13.0',lng='77.5').data)
        self.assertIn(b'Leave applied',post('/leaves',type='Casual',start='2027-01-04',end='2027-01-05',reason='x').data)
        for u in ['/','/profile','/attendance','/leaves']: self.assertEqual(c.get(u).status_code,200,u)
        self.assertEqual(c.get('/admin/employees').status_code,403)
if __name__=='__main__': unittest.main()
