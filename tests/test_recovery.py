from contextlib import redirect_stdout
import io
from dataclasses import replace
from datetime import date, datetime, timedelta
import json
import tempfile
from pathlib import Path
from unittest.mock import Mock, MagicMock, patch
import unittest
from monitor.scope import resolve_public_scope, VERIFIED_SUBSET
from monitor.shared.scope import MonitoringScope
from monitor.shared.domain import JST, ScanError
from monitor.shared.calendar import load_calendar
from monitor.shared.telegram import MockTelegramAdapter
from monitor.core import plan
from monitor.runtime import run_once, main, exit_code
from monitor.storage import StorageError
from tests.support import scan, T0
from tests import test_deployment as legacy


class MonthEndScope(unittest.TestCase):
    def test_verified_subset_reproduces_november_30_and_short_months(self):
        for anchor,end in [
            (date(2026,11,30),date(2026,12,30)),
            (date(2026,2,28),date(2026,3,28)),
            (date(2028,2,29),date(2028,3,29)),
            (date(2026,4,30),date(2026,5,30)),
            (date(2026,6,30),date(2026,7,30)),
            (date(2026,9,30),date(2026,10,30)),
        ]:
            with self.subTest(anchor=anchor):
                with self.assertRaisesRegex(ValueError,'BOOKABLE_BOUNDARY_UNVERIFIED'):
                    MonitoringScope().resolve(anchor=anchor)
                scope=resolve_public_scope(anchor=anchor)
                self.assertEqual((scope.mode,scope.end_date,scope.boundary_source),('CUSTOM',end,VERIFIED_SUBSET))
                self.assertEqual(scope.expected_days,(end-anchor).days+1)
                self.assertEqual(scope.expected_slots,scope.expected_days*14)
        self.assertEqual(resolve_public_scope(anchor=date(2026,11,30)).expected_slots,434)

    def test_long_months_leap_year_year_crossing_and_normal_days_keep_original_scope(self):
        for anchor,end in [(date(2026,1,31),date(2026,2,28)),
                           (date(2028,1,31),date(2028,2,29)),
                           (date(2026,3,31),date(2026,4,30)),
                           (date(2026,5,31),date(2026,6,30)),
                           (date(2026,12,31),date(2027,1,31)),
                           (date(2026,12,1),date(2027,1,1)),
                           (date(2026,11,29),date(2026,12,29))]:
            with self.subTest(anchor=anchor):
                scope=resolve_public_scope(anchor=anchor)
                self.assertEqual(scope,MonitoringScope().resolve(anchor=anchor))
                self.assertEqual((scope.mode,scope.end_date),('ALL_BOOKABLE',end))

    def test_missing_or_invalid_policy_never_falls_back(self):
        with tempfile.TemporaryDirectory() as folder:
            policy=Path(folder)/'policy.json'
            for body in [None,'{}','{"rule":"invented"}']:
                if body is not None:policy.write_text(body)
                with self.assertRaisesRegex(ValueError,'BOOKABLE_BOUNDARY_UNVERIFIED'):
                    resolve_public_scope(anchor=date(2026,11,30),policy_path=policy)

    def test_before_opening_no_storage_calls_and_utc_jst_anchor(self):
        db=Mock();at=datetime(2026,11,30,6,59,tzinfo=JST)
        out=run_once(db,Mock(),Mock(),'-1001',clock=lambda:at,notification_version=2)
        self.assertEqual(out['reason'],'OUTSIDE_VERIFIED_OPERATING_HOURS');db.call.assert_not_called()
        utc=datetime.fromisoformat('2026-11-29T23:00:00+00:00')
        scope=resolve_public_scope(anchor=utc.astimezone(JST).date())
        self.assertEqual(scope.start_date,date(2026,11,30))

    def test_host_collector_uses_subset_and_closes_browser(self):
        from monitor.collector import PublicCollector
        at=datetime(2026,11,30,8,tzinfo=JST)
        factory=MagicMock();pw=factory.return_value.__enter__.return_value
        browser=pw.chromium.launch.return_value;ctx=browser.new_context.return_value
        ctx.new_page.return_value=Mock()
        expected=Mock()
        with patch('monitor.collector.collect_scope_pages',return_value=expected) as collect:
            self.assertIs(PublicCollector(playwright_factory=factory)(started_at=at),expected)
        self.assertEqual(collect.call_args.kwargs['scope'].expected_slots,434)
        self.assertEqual(collect.call_args.kwargs['scope'].mode,'CUSTOM')
        ctx.close.assert_called_once();browser.close.assert_called_once()

    def test_unread_tail_expires_without_reserved_transition_or_lost_notification(self):
        at=datetime(2026,11,30,8,tzinfo=JST)
        tail=(date(2026,12,31),'A','20:30')
        old=plan({'source':{'revision':0,'baseline':None},'slots':[],'opportunities':[],
                  'batches':[],'members':[],'jobs':[]},
                 scan(at,days=32,available={tail}),load_calendar(now=at),now=at+timedelta(seconds=2),notification_version=2)
        snapshot={k:old[k] for k in ['slots','opportunities','batches','members']}
        snapshot.update(source={'revision':1,'baseline':'QUIET'},jobs=[])
        later=at+timedelta(minutes=15)
        subset=replace(scan(later,days=31,available=set()),scope_mode='CUSTOM',boundary_source=VERIFIED_SUBSET)
        delta=plan(snapshot,subset,load_calendar(now=later),now=later+timedelta(seconds=2),notification_version=2)
        self.assertEqual(delta['jobs'],[])
        self.assertEqual(delta['opportunities'][0]['reason'],'OUT_OF_SCOPE')
        self.assertEqual(delta['opportunities'][0]['state'],'EXPIRED')
        self.assertFalse(any(t['slot_id'].startswith('2026-12-31') for t in delta['transitions']))
        self.assertEqual(delta['scan']['window_end'],'2026-12-30')


class VerifiedRangeIntegration(unittest.TestCase):
    setUp=legacy.Integration.setUp
    tearDown=legacy.Integration.tearDown
    snapshot=legacy.Integration.snapshot

    def test_complete_declared_range_persists_but_full_scope_reports_partial(self):
        self.now=datetime(2026,11,30,8,tzinfo=JST);self.db.clock(self.now)
        sample=replace(scan(self.now-timedelta(seconds=2),days=31),scope_mode='CUSTOM',boundary_source=VERIFIED_SUBSET)
        with patch.object(self.db,'call',wraps=self.db.call) as calls:
            result=run_once(self.db,lambda **_:sample,self.telegram,'-1001',clock=lambda:self.now,notification_version=2)
        committed=next(c.args[1] for c in calls.call_args_list if c.args[0]=='commit')
        self.assertEqual((result['status'],result['range_status'],result['scope_mode']),('PARTIAL','COMPLETE','CUSTOM'))
        self.assertFalse(result['full_bookable_verified']);self.assertEqual(result['cells'],434)
        state=self.snapshot()
        self.assertEqual(state['source']['last_status'],'COMPLETE')
        self.assertEqual(state['source']['baseline'],'QUIET')
        self.assertEqual(committed['scan']['window_end'],'2026-12-30')
        before=state['slots'];self.now+=timedelta(minutes=15);self.db.clock(self.now)
        def fail(**_):raise ScanError('TIMEOUT',days_read=1,slots_read=14)
        out=run_once(self.db,fail,self.telegram,'-1001',clock=lambda:self.now,notification_version=2)
        self.assertEqual(out['status'],'PARTIAL');self.assertEqual(self.snapshot()['slots'],before)
        self.assertEqual(len(self.telegram.calls),0)


class BookingDiagnostics(unittest.TestCase):
    def test_timeout_records_only_fixed_phase_kind_duration_without_resubmit(self):
        from booking.collector import collect
        from playwright.sync_api import TimeoutError
        diagnostics=[];page=Mock()
        with patch('booking.collector.open_login_page',side_effect=TimeoutError('RAW_SECRET_MUST_NOT_APPEAR')):
            result=collect(page,'A',('private-login','private-password'),diagnostic=diagnostics.append)
        self.assertEqual((result['status'],result['code']),('FAILED','WEBSITE_OR_READ_ERROR'))
        self.assertEqual(diagnostics[0]['phase'],'OPEN_LOGIN_PAGE')
        self.assertEqual(diagnostics[0]['exception_kind'],'TIMEOUT')
        self.assertEqual(set(diagnostics[0]),{'phase','exception_kind','elapsed_ms'})
        self.assertNotIn('RAW_SECRET',json.dumps(diagnostics))
        page.get_by_role.assert_not_called()

    def test_credentials_missing_do_not_login_or_emit_secret_diagnostics(self):
        from booking.collector import collect
        diagnostics=[];page=Mock()
        result=collect(page,'B',('',''),diagnostic=diagnostics.append)
        self.assertEqual(result['code'],'CREDENTIALS_MISSING');self.assertEqual(diagnostics,[])
        page.goto.assert_not_called()


def healthy():
    return dict(status='PARTIAL',reason='BOOKABLE_BOUNDARY_UNVERIFIED',scope_mode='CUSTOM',
                range_status='COMPLETE',full_bookable_verified=False,d1_commit_succeeded=True,
                eligibility_status='COMPLETE',eligibility_incomplete_slots=0,uncertain=0,
                execution_allowed=False,auto_booking_allowed=False)


class CustomExit(unittest.TestCase):
    def invoke(self,report=None,error=None):
        out=io.StringIO()
        with patch('sys.argv',['monitor','--dry-run']),patch('monitor.dry_run.run',return_value=report,side_effect=error),redirect_stdout(out):
            code=main()
        return code,json.loads(out.getvalue())

    def test_safe_custom_cli_succeeds_without_relabelling_partial(self):
        report=healthy();code,printed=self.invoke(report)
        self.assertEqual(code,0);self.assertEqual(printed,report)

    def test_partial_with_any_other_problem_still_exits_two(self):
        changes=[{'reason':reason} for reason in ['TIMEOUT','SOURCE_INCOMPLETE','STORAGE_UNAVAILABLE','UNCERTAIN','TELEGRAM_REJECTED']]
        changes += [dict(status='FAILED'),dict(range_status='PARTIAL'),dict(scope_mode='ALL_BOOKABLE'),
                    dict(full_bookable_verified=True),dict(d1_commit_succeeded=False),
                    dict(eligibility_status='DATA_INCOMPLETE'),dict(eligibility_incomplete_slots=1),
                    dict(unresolved_jobs=1),dict(uncertain=1),dict(storage_error='STORAGE_UNAVAILABLE')]
        for change in changes:
            with self.subTest(change=change):self.assertEqual(self.invoke({**healthy(),**change})[0],2)
        missing=healthy();missing.pop('d1_commit_succeeded')
        self.assertEqual(self.invoke(missing)[0],2)

    def test_real_scan_or_storage_exceptions_keep_exit_two(self):
        for error in [ScanError('TIMEOUT'),ScanError('SOURCE_INCOMPLETE'),StorageError()]:
            with self.subTest(error=error.code):
                code,report=self.invoke(error=error)
                self.assertEqual(code,2);self.assertEqual(report['status'],'FAILED')
                self.assertEqual(report['reason'],error.code)

    def run_custom(self,*,commit_error=False,release_error=False,jobs=()):
        at=datetime(2026,11,30,8,tzinfo=JST)
        fixture=replace(scan(at-timedelta(seconds=2),days=31),scope_mode='CUSTOM',boundary_source=VERIFIED_SUBSET)
        storage=Mock();snapshots=0
        def call(command,payload):
            nonlocal snapshots
            if command=='acquire':return {'owner':'fixture','fence':1}
            if command=='snapshot':
                snapshots+=1
                return {'source':{'last_scan':None},'jobs':[] if snapshots==1 else list(jobs)}
            if command=='commit' and commit_error:raise StorageError()
            if command=='release' and release_error:raise StorageError()
            return {'ok':True}
        storage.call.side_effect=call
        with patch('monitor.runtime.plan',return_value={'scan':{'id':'fixture-scan'}}):
            report=run_once(storage,lambda **_:fixture,MockTelegramAdapter(),'-1001',clock=lambda:at,
                            notification_version=2,max_sends=0)
        return report,storage

    def test_commit_marker_only_after_successful_storage_commit(self):
        report,storage=self.run_custom()
        self.assertTrue(report['d1_commit_succeeded']);self.assertEqual(exit_code(report),0)
        self.assertIn('commit',[c.args[0] for c in storage.call.call_args_list])
        with self.assertRaises(StorageError):self.run_custom(commit_error=True)

    def test_release_storage_failure_prevents_success(self):
        report,_=self.run_custom(release_error=True)
        self.assertEqual(report['storage_error'],'STORAGE_UNAVAILABLE')
        self.assertEqual(report['reason'],'BOOKABLE_BOUNDARY_UNVERIFIED')
        self.assertEqual(exit_code(report),2)

    def test_persistent_unresolved_jobs_prevent_custom_success(self):
        for state in ['PENDING','FAILED','IN_FLIGHT','UNCERTAIN']:
            with self.subTest(state=state):
                report,_=self.run_custom(jobs=[{'kind':'SEND','status':state}])
                self.assertEqual(exit_code(report),2)

    def test_normal_success_and_not_run_preserved(self):
        for status in ['COMPLETE','NOT_RUN']:
            self.assertEqual(self.invoke(dict(status=status))[0],0)


if __name__=='__main__':unittest.main()
