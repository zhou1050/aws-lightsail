import inspect
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, ReadTimeoutError
from botocore.stub import Stubber
from fastapi import HTTPException, Response
from pydantic import ValidationError
from app.deps import get_current_admin
from app.routers import credentials
from app.schemas import QuotaCaseMessageRequest
from app.services import quota_requests as service
from app.services.lightsail import LightsailError

class QuotaCommunicationsTests(unittest.TestCase):
    def setUp(self):
        self.quota_patch=patch.object(service,'client_for')
        self.support_patch=patch.object(service,'support_client_for')
        self.quota=self.quota_patch.start().return_value
        self.support=self.support_patch.start().return_value
        self.addCleanup(self.quota_patch.stop);self.addCleanup(self.support_patch.stop)
        self.raw={'Id':'req','ServiceCode':'lightsail','CaseId':'12345','Status':'CASE_OPENED'}
        self.quota.get_requested_service_quota_change.return_value={'RequestedQuota':self.raw}
        self.case={'caseId':'case-real','displayId':'12345','status':'pending-amazon','subject':'Lightsail quota'}
        self.support.describe_cases.return_value={'cases':[self.case]}
        self.support.describe_communications.return_value={'communications':[{'body':'hello','submittedBy':'AWS Support','timeCreated':'2026-12-17T01:00:00Z','attachmentSet':[{'fileName':'details.txt'}]}],'nextToken':'next'}
        self.support.add_communication_to_case.return_value={'result':True}
    def read(self, token=None):
        return service.communications('ak','sk','ap-northeast-1','req',token)
    def send(self, body='Please review'):
        return service.send_communication('ak','sk','ap-northeast-1','req',body)
    def test_read_maps_numeric_case_and_preserves_pagination_and_attachments(self):
        result=self.read('token')
        self.support.describe_cases.assert_called_once_with(displayId='12345',includeResolvedCases=True,includeCommunications=False)
        self.support.describe_communications.assert_called_once_with(caseId='case-real',maxResults=50,nextToken='token')
        self.assertEqual(result['communications'][0]['body'],'hello')
        self.assertEqual(result['communications'][0]['attachments'],['details.txt'])
        self.assertEqual(result['next_token'],'next')
    def test_opaque_case_mapping_and_successful_send(self):
        self.raw['CaseId']='case-real'
        self.assertIn('成功',self.send()['message'])
        self.support.describe_cases.assert_called_once_with(caseIdList=['case-real'],includeResolvedCases=True,includeCommunications=False)
        self.support.add_communication_to_case.assert_called_once_with(caseId='case-real',communicationBody='Please review')
    def test_no_case_or_unrelated_service_does_not_access_support(self):
        for values in [{'CaseId':None},{'CaseId':'12345','ServiceCode':'ec2'}]:
            self.raw.update(values)
            with self.assertRaises(LightsailError):self.send()
        self.support.describe_cases.assert_not_called()
        self.support.add_communication_to_case.assert_not_called()
    def test_wrong_or_ambiguous_case_cannot_send(self):
        for rows in [[],[{'caseId':'other','displayId':'000'}],[self.case,self.case]]:
            self.support.describe_cases.return_value={'cases':rows}
            with self.assertRaises(LightsailError):self.send()
        self.support.add_communication_to_case.assert_not_called()
    def test_resolved_case_can_be_read_but_not_implicitly_reopened(self):
        self.case['status']='resolved'
        self.assertEqual(self.read()['case']['status'],'resolved')
        with self.assertRaises(LightsailError):self.send()
        self.support.add_communication_to_case.assert_not_called()
    def test_plan_and_permission_errors_are_sanitized(self):
        for code in ['SubscriptionRequiredException','AccessDeniedException']:
            self.support.describe_communications.side_effect=ClientError({'Error':{'Code':code,'Message':'private-secret'}},'DescribeCommunications')
            with self.assertRaises(LightsailError) as caught:self.read()
            self.assertNotIn('private-secret',caught.exception.message)
            self.assertIn(caught.exception.code,{'SupportPlanRequired','AccessDenied'})
        self.support.add_communication_to_case.assert_not_called()
    def test_failed_send_keeps_uncertainty_and_is_not_replayed(self):
        self.support.add_communication_to_case.side_effect=ReadTimeoutError(endpoint_url='https://invalid.example')
        with self.assertRaises(LightsailError) as caught:self.send()
        self.assertEqual(caught.exception.code,'CommunicationUnknown')
        self.support.add_communication_to_case.assert_called_once()
    def test_false_result_and_blank_message_never_claim_success(self):
        self.support.add_communication_to_case.return_value={'result':False}
        with self.assertRaises(LightsailError):self.send()
        self.support.add_communication_to_case.reset_mock()
        for text in [' ', 'a'*8001]:
            with self.assertRaises(LightsailError):self.send(text)
        self.support.add_communication_to_case.assert_not_called()
        self.assertEqual(QuotaCaseMessageRequest(region='ap-northeast-1',message='a'*8000).region,'ap-northeast-1')
        with self.assertRaises(ValidationError):QuotaCaseMessageRequest(region='bad',message='x')
    def test_confirmation_and_ownership_precede_any_aws_request(self):
        with patch.object(service,'send_communication') as send:
            with self.assertRaises(HTTPException):
                credentials.send_quota_communication(2,'req',QuotaCaseMessageRequest(region='ap-northeast-1',message='hello'),user=SimpleNamespace(id=1),db=MagicMock())
            db=MagicMock();db.query.return_value.filter_by.return_value.first.return_value=None
            with self.assertRaises(HTTPException):
                credentials.send_quota_communication(2,'req',QuotaCaseMessageRequest(region='ap-northeast-1',message='hello',confirm_send=True),user=SimpleNamespace(id=1),db=db)
            send.assert_not_called()
        for fn in [credentials.send_quota_communication,credentials.get_quota_communications]:
            self.assertIs(inspect.signature(fn).parameters['user'].default.dependency,get_current_admin)
    def test_read_no_store_and_audit_never_includes_body(self):
        db=MagicMock();response=Response()
        with patch.object(credentials,'_owned_credential',return_value=(None,'ak','sk')):
            credentials.get_quota_communications(2,'req',response,region='ap-northeast-1',next_token=None,user=SimpleNamespace(id=1),db=db)
            result=credentials.send_quota_communication(2,'req',QuotaCaseMessageRequest(region='ap-northeast-1',message='private-secret',confirm_send=True),user=SimpleNamespace(id=1),db=db)
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.assertNotIn('private-secret',db.add.call_args.args[0].message)
        self.assertIn('成功',result['message'])
    def test_audit_failure_does_not_turn_delivered_message_into_failed_send(self):
        db=MagicMock();db.commit.side_effect=RuntimeError('db busy')
        with patch.object(credentials,'_owned_credential',return_value=(None,'ak','sk')):
            result=credentials.send_quota_communication(2,'req',QuotaCaseMessageRequest(region='ap-northeast-1',message='body',confirm_send=True),user=SimpleNamespace(id=1),db=db)
        self.assertIn('已确认',result['message']);self.assertIn('日志暂未保存',result['message'])
        self.support.add_communication_to_case.assert_called_once()
        db.rollback.assert_called_once()
    def test_current_sdk_contract_for_read_and_send(self):
        client=boto3.client('support',region_name='us-east-1',aws_access_key_id='test',aws_secret_access_key='test',config=Config(retries={'total_max_attempts':1}))
        with Stubber(client) as stub,patch.object(service,'support_client_for',return_value=client):
            for operation in ['read','send']:
                stub.add_response('describe_cases',{'cases':[self.case]},{'displayId':'12345','includeResolvedCases':True,'includeCommunications':False})
                if operation=='read':
                    stub.add_response('describe_communications',{'communications':[{'caseId':'case-real','body':'reply','submittedBy':'AWS','timeCreated':'2026-12-17T01:00:00Z'}]},{'caseId':'case-real','maxResults':50})
                    self.assertEqual(self.read()['communications'][0]['body'],'reply')
                else:
                    stub.add_response('add_communication_to_case',{'result':True},{'caseId':'case-real','communicationBody':'Please review'})
                    self.send()
            stub.assert_no_pending_responses()
