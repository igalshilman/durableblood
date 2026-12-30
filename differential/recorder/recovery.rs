//! Records what the tests ask of the explicit recovery VM, in the format of its corpus.
use crate::explicit_recovery::{CoreExplicitRecoveryVM as Inner, *};
use crate::{
    AttachInvocationTarget, CallHandle, Error, HeaderMap, NonEmptyValue, NotificationHandle,
    SendHandle, Target, VMResult, Value,
};
use bytes::Bytes;
use std::cell::RefCell;
use std::fmt::Write as _;
use std::time::Duration;

fn hex(bytes: &[u8]) -> String {
    if bytes.is_empty() {
        return "-".into();
    }
    bytes.iter().fold(String::new(), |mut s, b| {
        write!(s, "{b:02x}").unwrap();
        s
    })
}

/// Spaces and colons separate words and their parts.
fn text(s: &str) -> String {
    match s {
        "" => "''".into(),
        s => s
            .replace(' ', "\u{E000}")
            .replace(':', "\u{E001}")
            .replace('\n', "\u{E002}"),
    }
}

fn opt(s: &Option<String>) -> String {
    s.as_ref().map_or("-".into(), |s| text(s))
}

fn pairs<'a>(of: impl IntoIterator<Item = (&'a str, &'a str)>, inner: &str, outer: &str) -> String {
    let all: Vec<String> = of
        .into_iter()
        .map(|(k, v)| format!("{}{inner}{}", text(k), text(v)))
        .collect();
    if all.is_empty() {
        "-".into()
    } else {
        all.join(outer)
    }
}

fn value(v: &NonEmptyValue) -> String {
    match v {
        NonEmptyValue::Success(b) => format!("s:{}", hex(b)),
        NonEmptyValue::Failure(f) => {
            let mut s = format!("f:{}:{}", f.code, text(&f.message));
            for (k, v) in &f.metadata {
                write!(s, ":{}:{}", text(k), text(v)).unwrap();
            }
            s
        }
    }
}

fn maybe(v: &Option<NonEmptyValue>) -> String {
    v.as_ref().map_or("-".into(), value)
}

fn span(s: Option<SpanId>) -> String {
    s.map_or("-".into(), |s| u32::from(s).to_string())
}

fn scope(s: StateScope) -> &'static str {
    match s {
        StateScope::UserObject => "uo",
        StateScope::SystemObject => "so",
        StateScope::UserInvocation => "ui",
        StateScope::SystemInvocation => "si",
    }
}

fn options(o: &ActionOptions) -> String {
    let record = match o.record {
        RecordLevel::Default => 0,
        RecordLevel::None => 1,
        RecordLevel::Summary => 2,
        RecordLevel::Full => 3,
    };
    format!("{}:{}:{record}", opt(&o.name), span(o.parent_span))
}

fn target(t: &Target) -> String {
    let headers = pairs(t.headers.iter().map(|h| (&*h.key, &*h.value)), "=", ";");
    format!(
        "{} {} {} {} {} {} {headers}",
        text(&t.service),
        text(&t.handler),
        opt(&t.key),
        opt(&t.idempotency_key),
        opt(&t.scope),
        opt(&t.limit_key)
    )
}

fn attach(t: &AttachInvocationTarget) -> String {
    match t {
        AttachInvocationTarget::InvocationId(i) => format!("i:{}", text(i)),
        AttachInvocationTarget::WorkflowId { name, key, scope } => {
            format!("w:{}:{}:{}", text(name), text(key), opt(scope))
        }
        AttachInvocationTarget::IdempotencyId {
            service_name,
            service_key,
            handler_name,
            idempotency_key,
            scope,
        } => format!(
            "p:{}:{}:{}:{}:{}",
            text(service_name),
            opt(service_key),
            text(handler_name),
            text(idempotency_key),
            opt(scope)
        ),
    }
}

fn at(d: &Option<Duration>) -> String {
    match d {
        None => "-".into(),
        Some(Duration::MAX) => "max".into(),
        Some(d) => d.as_millis().to_string(),
    }
}

fn h(h: &NotificationHandle) -> String {
    format!("h{}", u32::from(*h))
}

fn oh(handle: &Option<NotificationHandle>) -> String {
    handle.as_ref().map_or("none".into(), h)
}

fn ok(_: &()) -> String {
    "ok".into()
}

fn show_value(value: &Value) -> String {
    match value {
        Value::Void => "void".into(),
        Value::Success(b) => format!("s:{}", hex(b)),
        Value::Failure(f) => {
            let mut s = format!("f:{}:{}", f.code, f.message);
            for (k, v) in &f.metadata {
                write!(s, ":{k}:{v}").unwrap();
            }
            s
        }
        Value::StateKeys(keys) => format!("keys:{}", keys.join(",")),
        Value::InvocationId(id) => format!("id:{id}"),
    }
}

fn show_input(i: &Input) -> String {
    let headers: Vec<String> = i
        .headers
        .iter()
        .map(|h| format!("{}={}", h.key, h.value))
        .collect();
    let or = |o: &Option<String>| o.as_ref().map_or("-".to_string(), |s| format!("'{s}'"));
    format!(
        "{} [{}] [{}] {} {} {} {} {}",
        i.invocation_id,
        i.key,
        headers.join(","),
        hex(&i.input),
        or(&i.scope),
        or(&i.limit_key),
        or(&i.idempotency_key),
        i.attempt
    )
}

fn answer<T>(r: &VMResult<T>, show: impl FnOnce(&T) -> String) -> String {
    match r {
        Ok(v) => show(v),
        Err(e) => {
            let invalid = if e.is_invalid_input() { "i" } else { "" };
            format!("E{}{invalid} {}", e.code(), e.message().replace('\n', "\\n"))
        }
    }
}

/// The VM, and the lines of its script.
#[derive(Debug)]
pub struct CoreExplicitRecoveryVM {
    vm: Inner,
    log: RefCell<String>,
    unread: Vec<Bytes>,
}

impl CoreExplicitRecoveryVM {
    fn done(&mut self, line: String, answer: String) {
        let out = self.vm.take_output();
        let hex = hex(&out);
        if !out.is_empty() {
            self.unread.push(out);
        }
        self.note(line, answer, &hex);
    }

    fn note(&self, line: String, answer: String, output: &str) {
        let (state, cancelled) = (self.vm.state(), self.vm.is_cancelled());
        let close = self.vm.should_close_output();
        write!(
            self.log.borrow_mut(),
            "{line}\n= {answer}\n@ {state:?} {cancelled} {close}\n> {output}\n"
        )
        .unwrap();
    }
}

impl Drop for CoreExplicitRecoveryVM {
    fn drop(&mut self) {
        use std::io::Write;
        let Ok(path) = std::env::var("RECORD_RECOVERY") else {
            return;
        };
        let mut file = std::fs::OpenOptions::new()
            .append(true)
            .create(true)
            .open(path)
            .unwrap();
        let thread = std::thread::current();
        let test = thread.name().unwrap_or("?");
        writeln!(file, "# {test}\n{}", self.log.borrow()).unwrap();
    }
}

macro_rules! record {
    ($self:ident, $line:expr, $call:expr, $show:expr) => {{
        let line: String = $line;
        let r = $call;
        let shown = answer(&r, $show);
        $self.done(line, shown);
        r
    }};
}

impl ExplicitRecoveryVM for CoreExplicitRecoveryVM {
    fn new(headers: impl HeaderMap, o: Options) -> VMResult<Self> {
        let log = format!("new {}\n", o.keep_written_values_up_to);
        Ok(Self {
            vm: Inner::new(headers, o)?,
            log: RefCell::new(log),
            unread: vec![],
        })
    }
    fn get_response_head(&self) -> ResponseHead {
        self.vm.get_response_head()
    }
    fn notify_input(&mut self, buffer: Bytes) {
        let line = format!("in {}", hex(&buffer));
        self.vm.notify_input(buffer);
        self.done(line, "ok".into());
    }
    fn notify_input_closed(&mut self) {
        self.vm.notify_input_closed();
        self.done("close".into(), "ok".into());
    }
    fn take_output(&mut self) -> Bytes {
        if self.unread.is_empty() {
            Bytes::new()
        } else {
            self.unread.remove(0)
        }
    }
    fn should_close_output(&self) -> bool {
        self.vm.should_close_output()
    }
    fn is_ready_to_execute(&self) -> VMResult<bool> {
        let r = self.vm.is_ready_to_execute();
        self.note("ready".into(), answer(&r, |b| b.to_string()), "-");
        r
    }
    fn get_input(&mut self) -> VMResult<Input> {
        record!(self, "input".into(), self.vm.get_input(), show_input)
    }
    fn is_feature_supported(&self, feature: u32) -> bool {
        let r = self.vm.is_feature_supported(feature);
        self.note(format!("feature {feature}"), r.to_string(), "-");
        r
    }
    fn take_next_notification(&mut self) -> VMResult<Option<Notification>> {
        record!(self, "take".into(), self.vm.take_next_notification(), |n| n
            .as_ref()
            .map_or("none".into(), |n| format!("{} {}", h(&n.handle), show_value(&n.value))))
    }
    fn cmd_state_get(&mut self, s: StateScope, key: String, o: ActionOptions) -> VMResult<NotificationHandle> {
        let line = format!("get {} {} {}", scope(s), text(&key), options(&o));
        record!(self, line, self.vm.cmd_state_get(s, key, o), h)
    }
    fn cmd_state_get_keys(&mut self, s: StateScope, o: ActionOptions) -> VMResult<NotificationHandle> {
        let line = format!("keys {} {}", scope(s), options(&o));
        record!(self, line, self.vm.cmd_state_get_keys(s, o), h)
    }
    fn cmd_state_set(&mut self, s: StateScope, key: String, v: Bytes, o: ActionOptions, want: bool) -> VMResult<Option<NotificationHandle>> {
        let line = format!("set {} {} {} {} {}", scope(s), text(&key), hex(&v), options(&o), want as u8);
        record!(self, line, self.vm.cmd_state_set(s, key, v, o, want), oh)
    }
    fn cmd_state_clear(&mut self, s: StateScope, key: String, o: ActionOptions, want: bool) -> VMResult<Option<NotificationHandle>> {
        let line = format!("clear {} {} {} {}", scope(s), text(&key), options(&o), want as u8);
        record!(self, line, self.vm.cmd_state_clear(s, key, o, want), oh)
    }
    fn cmd_state_clear_all(&mut self, s: StateScope, o: ActionOptions, want: bool) -> VMResult<Option<NotificationHandle>> {
        let line = format!("clearall {} {} {}", scope(s), options(&o), want as u8);
        record!(self, line, self.vm.cmd_state_clear_all(s, o, want), oh)
    }
    fn cmd_call(&mut self, t: Target, input: Bytes, invoke_at: Option<Duration>, o: ActionOptions) -> VMResult<CallHandle> {
        let line = format!("call {} {} {} {}", target(&t), hex(&input), at(&invoke_at), options(&o));
        record!(self, line, self.vm.cmd_call(t, input, invoke_at, o), |c| format!(
            "{} {}",
            h(&c.invocation_id_notification_handle),
            h(&c.call_notification_handle)
        ))
    }
    fn cmd_send(&mut self, t: Target, input: Bytes, invoke_at: Option<Duration>, o: ActionOptions) -> VMResult<SendHandle> {
        let line = format!("send {} {} {} {}", target(&t), hex(&input), at(&invoke_at), options(&o));
        record!(self, line, self.vm.cmd_send(t, input, invoke_at, o), |s| h(
            &s.invocation_id_notification_handle
        ))
    }
    fn cmd_attach_invocation(&mut self, t: AttachInvocationTarget, o: ActionOptions) -> VMResult<NotificationHandle> {
        let line = format!("attach {} {}", attach(&t), options(&o));
        record!(self, line, self.vm.cmd_attach_invocation(t, o), h)
    }
    fn cmd_cancel_invocation(&mut self, id: String, o: ActionOptions, want: bool) -> VMResult<Option<NotificationHandle>> {
        let line = format!("cancel {} {} {}", text(&id), options(&o), want as u8);
        record!(self, line, self.vm.cmd_cancel_invocation(id, o, want), oh)
    }
    fn cmd_signal_read(&mut self, name: String, index: u32, o: ActionOptions) -> VMResult<NotificationHandle> {
        let line = format!("sigread {} {index} {}", text(&name), options(&o));
        record!(self, line, self.vm.cmd_signal_read(name, index, o), h)
    }
    fn cmd_signal_send(&mut self, id: String, name: String, v: Option<NonEmptyValue>, o: ActionOptions, want: bool) -> VMResult<Option<NotificationHandle>> {
        let line = format!("sigsend {} {} {} {} {}", text(&id), text(&name), maybe(&v), options(&o), want as u8);
        record!(self, line, self.vm.cmd_signal_send(id, name, v, o, want), oh)
    }
    fn cmd_flush(&mut self, o: ActionOptions) -> VMResult<NotificationHandle> {
        record!(self, format!("flush {}", options(&o)), self.vm.cmd_flush(o), h)
    }
    fn atomic_group_start(&mut self) -> VMResult<()> {
        record!(self, "gstart".into(), self.vm.atomic_group_start(), ok)
    }
    fn atomic_group_end(&mut self, o: ActionOptions, want: bool) -> VMResult<Option<NotificationHandle>> {
        let line = format!("gend {} {}", options(&o), want as u8);
        record!(self, line, self.vm.atomic_group_end(o, want), oh)
    }
    fn atomic_group_abort(&mut self) -> VMResult<Vec<NotificationHandle>> {
        record!(self, "gabort".into(), self.vm.atomic_group_abort(), |all| {
            let all: Vec<String> = all.iter().map(h).collect();
            format!("[{}]", all.join(","))
        })
    }
    fn span_start(&mut self, name: String, parent: Option<SpanId>) -> VMResult<SpanId> {
        let line = format!("span {} {}", text(&name), span(parent));
        record!(self, line, self.vm.span_start(name, parent), |s| u32::from(*s).to_string())
    }
    fn span_end(&mut self, s: SpanId, result: Option<NonEmptyValue>) -> VMResult<()> {
        let line = format!("spanend {} {}", span(Some(s)), maybe(&result));
        record!(self, line, self.vm.span_end(s, result), ok)
    }
    fn heartbeat(&mut self) -> VMResult<()> {
        record!(self, "beat".into(), self.vm.heartbeat(), ok)
    }
    fn end(&mut self, output: NonEmptyValue) -> VMResult<()> {
        record!(self, format!("end {}", value(&output)), self.vm.end(output), ok)
    }
    fn notify_error(&mut self, e: Error) {
        let line = format!(
            "err {} {} {} {} {:?} {}",
            e.code,
            text(&e.message),
            text(&e.stacktrace),
            at(&e.next_retry_delay),
            e.behavior,
            pairs(e.metadata.iter().map(|(k, v)| (&**k, &**v)), ":", ":")
        );
        self.vm.notify_error(e);
        self.done(line, "ok".into());
    }
    fn shutdown(&mut self) {
        self.vm.shutdown();
        self.done("shutdown".into(), "ok".into());
    }
    fn is_cancelled(&self) -> bool {
        self.vm.is_cancelled()
    }
    fn state(&self) -> AttemptState {
        self.vm.state()
    }
}
