//! Records what the tests ask of the VM, in the format of the differential corpus.
#![allow(dead_code)]
use super::super::{CoreVM as Inner, *};
use bytes::Bytes;
use std::cell::RefCell;
use std::fmt::Write as _;

fn hex(bytes: &[u8]) -> String {
    if bytes.is_empty() {
        return "-".into();
    }
    bytes.iter().fold(String::new(), |mut s, b| {
        write!(s, "{b:02x}").unwrap();
        s
    })
}
fn show_error(e: &Error) -> String {
    format!("E{} {}", e.code(), e.message().replace('\n', "\\n"))
}

fn show_value(v: Option<Value>) -> String {
    match v {
        None => "none".into(),
        Some(Value::Void) => "void".into(),
        Some(Value::Success(b)) => format!("s:{}", hex(&b)),
        Some(Value::Failure(f)) => {
            let mut s = format!("f:{}:{}", f.code, f.message);
            for (k, v) in f.metadata {
                write!(s, ":{k}:{v}").unwrap();
            }
            s
        }
        Some(Value::StateKeys(k)) => format!("keys:{}", k.join(",")),
        Some(Value::InvocationId(i)) => format!("id:{i}"),
    }
}

fn answer<T>(r: Result<T, Error>, show: impl FnOnce(T) -> String) -> String {
    match r {
        Ok(v) => show(v),
        Err(e) => show_error(&e),
    }
}

fn unit(r: Result<(), Error>) -> String {
    answer(r, |_| "ok".into())
}

fn handle(r: Result<NotificationHandle, Error>) -> String {
    answer(r, |h| format!("h{}", u32::from(h)))
}

fn bit(b: bool) -> char {
    if b {
        't'
    } else {
        'f'
    }
}

/// Spaces and colons separate words and their parts.
fn text(s: &str) -> String {
    if s.is_empty() { return "\'\'".into(); }
    s.replace(' ', "\u{E000}").replace(':', "\u{E001}").replace('\n', "\u{E002}")
}
fn opt(s: &Option<String>) -> String { s.as_ref().map(|s| text(s)).unwrap_or("-".into()) }
fn ms(d: &Option<Duration>) -> String { d.map(|d| d.as_millis().to_string()).unwrap_or("-".into()) }
fn failure(f: &TerminalFailure) -> String {
    let mut s = format!("{}:{}", f.code, text(&f.message));
    for (k, v) in &f.metadata { write!(s, ":{}:{}", text(k), text(v)).unwrap(); }
    s
}
fn value(v: &NonEmptyValue) -> String {
    match v { NonEmptyValue::Success(b) => format!("s:{}", hex(b)), NonEmptyValue::Failure(f) => format!("f:{}", failure(f)) }
}
fn po(o: &PayloadOptions) -> &'static str { if o.unstable_serialization { "1" } else { "0" } }
fn future(f: &UnresolvedFuture) -> String {
    let many = |k: &str, c: &Vec<UnresolvedFuture>| format!("{k}({})", c.iter().map(future).collect::<Vec<_>>().join(","));
    match f {
        UnresolvedFuture::Single(h) => u32::from(*h).to_string(),
        UnresolvedFuture::FirstCompleted(c) => many("F", c),
        UnresolvedFuture::AllCompleted(c) => many("A", c),
        UnresolvedFuture::FirstSucceededOrAllFailed(c) => many("S", c),
        UnresolvedFuture::AllSucceededOrFirstFailed(c) => many("R", c),
        UnresolvedFuture::Unknown(c) => many("U", c),
    }
}
fn target(t: &Target) -> String {
    format!("{} {} {} {} {} {} {} {}", text(&t.service), text(&t.handler), opt(&t.key), opt(&t.idempotency_key), opt(&t.scope), opt(&t.limit_key),
        match t.affinity { DeploymentAffinity::None => 0, DeploymentAffinity::Preferred => 1, DeploymentAffinity::Required => 2 },
        if t.headers.is_empty() { "-".into() } else { t.headers.iter().map(|h| format!("{}={}", text(&h.key), text(&h.value))).collect::<Vec<_>>().join(";") })
}
fn attach(t: &AttachInvocationTarget) -> String {
    match t {
        AttachInvocationTarget::InvocationId(i) => format!("i:{}", text(i)),
        AttachInvocationTarget::WorkflowId { name, key, scope } => format!("w:{}:{}:{}", text(name), text(key), opt(scope)),
        AttachInvocationTarget::IdempotencyId { service_name, service_key, handler_name, idempotency_key, scope } =>
            format!("r:{}:{}:{}:{}:{}", text(service_name), opt(service_key), text(handler_name), text(idempotency_key), opt(scope)),
    }
}
fn policy(p: &RetryPolicy) -> String {
    let c = |n: &Option<u32>| n.map(|n| n.to_string()).unwrap_or("-".into());
    let m = |o: &OnMaxAttempts| if matches!(o, OnMaxAttempts::Pause) { 1 } else { 0 };
    match p {
        RetryPolicy::Infinite => "inf".into(),
        RetryPolicy::None => "none".into(),
        RetryPolicy::FixedDelay { interval, max_attempts, max_duration, on_max_attempts } =>
            format!("fix:{}:{}:{}:{}", ms(interval), c(max_attempts), ms(max_duration), m(on_max_attempts)),
        RetryPolicy::Exponential { initial_interval, factor, max_interval, max_attempts, max_duration, on_max_attempts } =>
            format!("exp:{}:{}:{}:{}:{}:{}", initial_interval.as_millis(), (factor * 4.0) as u32, ms(max_interval), c(max_attempts), ms(max_duration), m(on_max_attempts)),
    }
}
fn error(e: &Error) -> String {
    format!("{} {} {} {} {}", e.code, text(&e.message), if format!("{:?}", e.behavior) == "Pause" { "1" } else { "0" }, text(&e.stacktrace), ms(&e.next_retry_delay))
}

pub struct CoreVM { vm: Inner, log: RefCell<String>, written: Vec<Bytes>, skip: bool }

impl CoreVM {
    pub fn resolve_unresolved_future(&self, f: UnresolvedFuture) -> crate::tests::messages::Future { self.vm.resolve_unresolved_future(f) }
    fn done(&mut self, line: String, answer: String) {
        let out = self.vm.take_output();
        write!(self.log.borrow_mut(), "{line}\n= {answer}\n> {}\n", hex(&out)).unwrap();
        if !out.is_empty() { self.written.push(out); }
    }
}

impl Drop for CoreVM {
    fn drop(&mut self) {
        if self.skip || self.log.borrow().lines().count() < 2 { return; }
        use std::io::Write;
        let path = std::env::var("RECORD").unwrap_or("/dev/null".into());
        let mut f = std::fs::OpenOptions::new().append(true).create(true).open(path).unwrap();
        let name = std::thread::current().name().unwrap_or("?").to_string();
        f.write_all(format!("# {name}\n{}\n", self.log.borrow()).as_bytes()).unwrap();
    }
}

macro_rules! rec { ($self:ident, $line:expr, $call:expr, $show:expr) => {{
    let line: String = $line; let r = $call; let shown = $show(&r); $self.done(line, shown); r
}}; }
fn s_unit(r: &VMResult<()>) -> String { match r { Ok(_) => "ok".into(), Err(e) => show_error(e) } }
fn s_handle(r: &VMResult<NotificationHandle>) -> String { match r { Ok(h) => format!("h{}", u32::from(*h)), Err(e) => show_error(e) } }
fn s_value(r: &VMResult<Option<Value>>) -> String { match r { Ok(v) => show_value(v.clone()), Err(e) => show_error(e) } }

impl VM for CoreVM {
    fn new(h: impl HeaderMap, options: VMOptions) -> VMResult<Self> {
        let ct = h.extract("content-type").ok().flatten().map(|s| s.to_string()).unwrap_or_default();
        let o = format!("new {} {} {} {} {} {}", ct.rsplit(".v").next().unwrap(),
            match options.implicit_cancellation { ImplicitCancellationOption::Disabled => 0,
                ImplicitCancellationOption::Enabled { cancel_children_calls: a, cancel_children_one_way_calls: b } => 4 + a as u8 + 2 * b as u8 },
            matches!(options.non_determinism_checks, NonDeterministicChecksOption::Enabled) as u8,
            match options.awaiting_on_policy { AwaitingOnPolicy::SendAlways => 0, AwaitingOnPolicy::DontSendWhenExecutingRun => 1, AwaitingOnPolicy::DontSend => 2 },
            match options.journal_mismatch_retry_behavior { JournalMismatchRetryBehavior::Pause => 0, JournalMismatchRetryBehavior::FailTerminally => 1, JournalMismatchRetryBehavior::FollowRetryPolicy => 2 },
            matches!(options.signal_delivery, SignalDelivery::Overwrite) as u8);
        Inner::new(h, options).map(|vm| CoreVM { vm, log: RefCell::new(o + "\n"), written: vec![], skip: ![".v7", ".v8", ".v9"].iter().any(|v| ct.ends_with(v)) })
    }
    fn get_response_head(&self) -> ResponseHead { self.vm.get_response_head() }
    fn notify_input(&mut self, b: Bytes) -> bool { rec!(self, format!("in {}", hex(&b)), self.vm.notify_input(b), |r: &bool| bit(*r).to_string()) }
    fn notify_input_closed(&mut self) { rec!(self, "close".into(), self.vm.notify_input_closed(), |_: &()| "ok".to_string()) }
    fn notify_error(&mut self, e: Error, about: Option<CommandRelationship>) {
        let n = |n: &Option<std::borrow::Cow<'static, str>>| n.as_ref().map(|s| text(s)).unwrap_or("-".into());
        let a = match &about { None => "-".into(), Some(CommandRelationship::Last) => "last".into(),
            Some(CommandRelationship::Next { ty, name }) => format!("next:{}:{}", text(&format!("{ty}")), n(name)),
            Some(CommandRelationship::Specific { command_index, ty, name }) => format!("at:{}:{}:{command_index}", text(&format!("{ty}")), n(name)) };
        rec!(self, format!("fail {} {a}", error(&e)), self.vm.notify_error(e, about), |_: &()| "ok".to_string())
    }
    fn take_output(&mut self) -> Bytes { if self.written.is_empty() { Bytes::new() } else { self.written.remove(0) } }
    fn is_ready_to_execute(&self) -> VMResult<bool> {
        let r = self.vm.is_ready_to_execute();
        let shown = match &r { Ok(b) => bit(*b).to_string(), Err(e) => show_error(e) };
        write!(self.log.borrow_mut(), "ready\n= {shown}\n> -\n").unwrap(); r
    }
    fn is_completed(&self, h: NotificationHandle) -> bool {
        let r = self.vm.is_completed(h);
        write!(self.log.borrow_mut(), "done {}\n= {}\n> -\n", u32::from(h), bit(r)).unwrap(); r
    }
    fn do_await(&mut self, f: UnresolvedFuture) -> VMResult<AwaitResponse> {
        rec!(self, format!("await {}", future(&f)), self.vm.do_await(f), |r: &VMResult<AwaitResponse>| match r {
            Err(e) => show_error(e),
            Ok(AwaitResponse::AnyCompleted) => "any".into(),
            Ok(AwaitResponse::WaitingExternalProgress { waiting_input, waiting_run_proposal }) => format!("wait {}{}", bit(*waiting_input), bit(*waiting_run_proposal)),
            Ok(AwaitResponse::ExecuteRun(h)) => format!("run {}", u32::from(*h)),
            Ok(AwaitResponse::CancelSignalReceived) => "cancel".into(),
            Ok(AwaitResponse::EphemeralNotificationReady(i)) => format!("eph {}", u32::from(*i)) })
    }
    fn take_notification(&mut self, h: NotificationHandle) -> VMResult<Option<Value>> { rec!(self, format!("take {}", u32::from(h)), self.vm.take_notification(h), s_value) }
    fn sys_input(&mut self) -> VMResult<Input> {
        rec!(self, "input".into(), self.vm.sys_input(), |r: &VMResult<Input>| match r { Err(e) => show_error(e), Ok(i) =>
            format!("{} {} [{}] [{}] {} {:?} {:?} {:?}", i.invocation_id, i.random_seed, i.key,
                i.headers.iter().map(|h| format!("{}={}", h.key, h.value)).collect::<Vec<_>>().join(","), hex(&i.input), i.scope, i.limit_key, i.idempotency_key) })
    }
    fn sys_state_get(&mut self, k: String, n: Option<String>, o: PayloadOptions) -> VMResult<NotificationHandle> { rec!(self, format!("get {} {} {}", text(&k), opt(&n), po(&o)), self.vm.sys_state_get(k, n, o), s_handle) }
    fn sys_state_get_keys(&mut self, n: Option<String>) -> VMResult<NotificationHandle> { rec!(self, format!("keys {}", opt(&n)), self.vm.sys_state_get_keys(n), s_handle) }
    fn ephemeral_state_get(&mut self, k: String) -> VMResult<EphemeralCompletionId> {
        rec!(self, format!("eget {}", text(&k)), self.vm.ephemeral_state_get(k), |r: &VMResult<EphemeralCompletionId>| match r { Ok(i) => format!("e{}", u32::from(*i)), Err(e) => show_error(e) })
    }
    fn take_ephemeral_notification(&mut self, i: EphemeralCompletionId) -> VMResult<Option<Value>> { rec!(self, format!("etake {}", u32::from(i)), self.vm.take_ephemeral_notification(i), s_value) }
    fn sys_state_set(&mut self, k: String, v: Bytes, n: Option<String>, o: PayloadOptions) -> VMResult<()> { rec!(self, format!("set {} {} {} {}", text(&k), hex(&v), opt(&n), po(&o)), self.vm.sys_state_set(k, v, n, o), s_unit) }
    fn sys_state_clear(&mut self, k: String, n: Option<String>) -> VMResult<()> { rec!(self, format!("clear {} {}", text(&k), opt(&n)), self.vm.sys_state_clear(k, n), s_unit) }
    fn sys_state_clear_all(&mut self, n: Option<String>) -> VMResult<()> { rec!(self, format!("clearall {}", opt(&n)), self.vm.sys_state_clear_all(n), s_unit) }
    fn sys_sleep(&mut self, n: String, w: Duration, now: Option<Duration>) -> VMResult<NotificationHandle> { rec!(self, format!("sleep {} {}", w.as_millis(), text(&n)), self.vm.sys_sleep(n, w, now), s_handle) }
    fn sys_call(&mut self, t: Target, i: Bytes, n: Option<String>, o: PayloadOptions) -> VMResult<CallHandle> {
        rec!(self, format!("call {} {} {} {}", target(&t), hex(&i), opt(&n), po(&o)), self.vm.sys_call(t, i, n, o),
            |r: &VMResult<CallHandle>| match r { Err(e) => show_error(e), Ok(c) => format!("c{} {}", u32::from(c.invocation_id_notification_handle), u32::from(c.call_notification_handle)) })
    }
    fn sys_send(&mut self, t: Target, i: Bytes, at: Option<Duration>, n: Option<String>, o: PayloadOptions) -> VMResult<SendHandle> {
        rec!(self, format!("send {} {} {} {} {}", target(&t), hex(&i), opt(&n), po(&o), ms(&at)), self.vm.sys_send(t, i, at, n, o),
            |r: &VMResult<SendHandle>| match r { Err(e) => show_error(e), Ok(c) => format!("h{}", u32::from(c.invocation_id_notification_handle)) })
    }
    fn sys_awakeable(&mut self) -> VMResult<AwakeableHandle> {
        rec!(self, "awk".into(), self.vm.sys_awakeable(), |r: &VMResult<AwakeableHandle>| match r { Err(e) => show_error(e), Ok(a) => format!("a{} {}", u32::from(a.handle), a.id) })
    }
    fn sys_complete_awakeable(&mut self, i: String, v: NonEmptyValue, o: PayloadOptions) -> VMResult<()> { rec!(self, format!("awkdone {} {} {}", text(&i), value(&v), po(&o)), self.vm.sys_complete_awakeable(i, v, o), s_unit) }
    fn create_signal_handle(&mut self, n: String) -> VMResult<NotificationHandle> { rec!(self, format!("sig {}", text(&n)), self.vm.create_signal_handle(n), s_handle) }
    fn sys_complete_signal(&mut self, i: String, n: String, v: NonEmptyValue) -> VMResult<()> { rec!(self, format!("sigdone {} {} {}", text(&i), text(&n), value(&v)), self.vm.sys_complete_signal(i, n, v), s_unit) }
    fn sys_get_promise(&mut self, k: String) -> VMResult<NotificationHandle> { rec!(self, format!("pget {}", text(&k)), self.vm.sys_get_promise(k), s_handle) }
    fn sys_peek_promise(&mut self, k: String) -> VMResult<NotificationHandle> { rec!(self, format!("ppeek {}", text(&k)), self.vm.sys_peek_promise(k), s_handle) }
    fn sys_complete_promise(&mut self, k: String, v: NonEmptyValue, o: PayloadOptions) -> VMResult<NotificationHandle> { rec!(self, format!("pdone {} {} {}", text(&k), value(&v), po(&o)), self.vm.sys_complete_promise(k, v, o), s_handle) }
    fn sys_run(&mut self, n: String) -> VMResult<RunHandle> {
        rec!(self, format!("run {}", text(&n)), self.vm.sys_run(n), |r: &VMResult<RunHandle>| match r { Err(e) => show_error(e), Ok(r) => format!("r{} {}", u32::from(r.handle), bit(r.replayed)) })
    }
    fn propose_run_completion(&mut self, h: NotificationHandle, v: RunExitResult, p: RetryPolicy) -> VMResult<()> {
        let trace = match &v { RunExitResult::RetryableFailure { error, .. } => text(&error.stacktrace), _ => "-".into() };
        let line = match &v {
            RunExitResult::Success(b) => format!("s:{} -", hex(b)),
            RunExitResult::TerminalFailure(f) => format!("f:{} -", failure(f)),
            RunExitResult::RetryableFailure { attempt_duration, error } => {
                let mut s = format!("e:{}:{}", error.code, text(&error.message));
                for (k, v) in &error.metadata { write!(s, ":{}:{}", text(k), text(v)).unwrap(); }
                format!("{s} {}", attempt_duration.as_millis())
            }
        };
        rec!(self, format!("prop {} {line} {} {trace}", u32::from(h), policy(&p)), self.vm.propose_run_completion(h, v, p), s_unit)
    }
    fn sys_cancel_invocation(&mut self, i: String) -> VMResult<()> { rec!(self, format!("cancel {}", text(&i)), self.vm.sys_cancel_invocation(i), s_unit) }
    fn sys_attach_invocation(&mut self, t: AttachInvocationTarget) -> VMResult<NotificationHandle> { rec!(self, format!("attach {}", attach(&t)), self.vm.sys_attach_invocation(t), s_handle) }
    fn sys_get_invocation_output(&mut self, t: AttachInvocationTarget) -> VMResult<NotificationHandle> { rec!(self, format!("output {}", attach(&t)), self.vm.sys_get_invocation_output(t), s_handle) }
    fn sys_write_output(&mut self, v: NonEmptyValue, o: PayloadOptions) -> VMResult<()> { rec!(self, format!("out {} {}", value(&v), po(&o)), self.vm.sys_write_output(v, o), s_unit) }
    fn sys_end(&mut self) -> VMResult<()> { rec!(self, "end".into(), self.vm.sys_end(), s_unit) }
    fn state(&self) -> State { self.vm.state() }
    fn last_command_index(&self) -> i64 { self.vm.last_command_index() }
}
