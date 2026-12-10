import unittest
from order_check_pr import green_run, status


class Publication(unittest.TestCase):
    def setUp(self):
        self.pr = dict(number=14, merged_at='date', head=dict(sha='h', ref='candidate'),
                       base=dict(sha='b', ref='main'))
        self.run = dict(id=42, head_sha='h', head_branch='candidate', event='pull_request',
                        path='.github/workflows/pqa.yml', status='completed',
                        conclusion='success', pull_requests=[])
        self.job = dict(name='validate', run_id=42, head_sha='h', conclusion='success')
        self.responses = {'commits/h/pulls':[self.pr], 'pulls/14':self.pr,
                          'actions/workflows/pqa.yml/runs':dict(workflow_runs=[self.run]),
                          'actions/runs/42/jobs':dict(jobs=[self.job])}

    def read(self, path, **params):
        return self.responses[path]

    def test_empty_links_before_and_after(self):
        self.assertEqual(status('h','b',14,self.read),'success')
        self.assertEqual(green_run('h','b',self.read),(14,42))
        self.run['pull_requests']=[self.pr]
        self.assertEqual(green_run('h','b',self.read),(14,42))

    def test_reject_conflicts(self):
        for obj,key in [(self.job,'head_sha'),(self.job,'conclusion'),(self.job,'run_id'),
                        (self.run,'head_sha'),(self.run,'event'),(self.run,'path'),
                        (self.run,'conclusion'),(self.pr['base'],'sha'),(self.pr['head'],'sha')]:
            original=obj[key]
            obj[key]='wrong'
            with self.assertRaises(ValueError):
                green_run('h','b',self.read)
            obj[key]=original
        self.run['pull_requests']=[dict(self.pr,number=15)]
        with self.assertRaises(ValueError):
            green_run('h','b',self.read)
        self.run['pull_requests']=[]
        self.responses['commits/h/pulls'].append(self.pr)
        with self.assertRaises(ValueError):
            green_run('h','b',self.read)
