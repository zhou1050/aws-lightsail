import unittest
from types import SimpleNamespace
from fastapi import Response, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from app.database import Base
from app.models import User, SavedBatchScript
from app.routers import saved_scripts as scripts

class SavedScriptsTest(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db=Session(self.engine)
        self.db.add(User(id=1,username='test',password_hash='unused'));self.db.commit()
        self.user=SimpleNamespace(id=1)
    def tearDown(self):
        self.db.close();self.engine.dispose()
    def test_multiple_plaintext_scripts_update_delete_and_no_store(self):
        body=scripts.ScriptBody(name='检查',command='echo private-token',timeout_seconds=120,concurrency=5)
        response=Response()
        first=scripts.create_script(body,response,self.user,self.db)
        second=scripts.create_script(scripts.ScriptBody(name='诊断',command='uname -a'),Response(),self.user,self.db)
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        raw=self.db.get(SavedBatchScript,first['id'])
        self.assertEqual(raw.command,body.command)
        self.assertEqual(first['command'],body.command)
        self.assertEqual(len(scripts.list_scripts(Response(),self.user,self.db)),2)
        scripts.update_script(first['id'],scripts.ScriptBody(name='已改',command='uptime'),Response(),self.user,self.db)
        self.assertEqual(scripts.list_scripts(Response(),self.user,self.db)[0]['command'],'uptime')
        scripts.delete_script(second['id'],self.user,self.db)
        self.assertEqual(len(scripts.list_scripts(Response(),self.user,self.db)),1)
    def test_ownership_and_blank_input(self):
        item=scripts.create_script(scripts.ScriptBody(name='name',command='true'),Response(),self.user,self.db)
        self.assertEqual(scripts.list_scripts(Response(),SimpleNamespace(id=2),self.db),[])
        for action in [lambda: scripts.update_script(item['id'],scripts.ScriptBody(name='bad',command='false'),Response(),SimpleNamespace(id=2),self.db),lambda:scripts.delete_script(item['id'],SimpleNamespace(id=2),self.db)]:
            with self.assertRaises(HTTPException) as error: action()
            self.assertEqual(error.exception.status_code,404)
        with self.assertRaises(HTTPException):
            scripts.create_script(scripts.ScriptBody(name=' ',command=' '),Response(),self.user,self.db)
