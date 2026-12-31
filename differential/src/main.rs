//! Writes the corpus of `restate/tests/differential_tests.blood`: random attempts of random handlers, with
//! what the Rust VM answered to every call and every byte it wrote.
//!
//!     cargo run --release -- <seed> <scripts> > ../restate/tests/differential.corpus
//!
//! Each script is one attempt. The next one often replays its journal, sometimes with the handler
//! changed, so that journal mismatches show too, and at times the runtime breaks the protocol.

use bytes::Bytes;
use prost::Message;
use restate_sdk_shared_core::service_protocol::{messages as pb, MessageType};
use restate_sdk_shared_core::*;
use std::collections::BTreeSet;
use std::fmt::Write;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::time::Duration;

struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
    fn below(&mut self, n: usize) -> usize {
        ((self.next() >> 11) % n as u64) as usize
    }
    fn percent(&mut self, p: usize) -> bool {
        self.below(100) < p
    }
    fn pick<'a, T>(&mut self, of: &'a [T]) -> &'a T {
        &of[self.below(of.len())]
    }
}

/// An operation, as the words of its line in the corpus.
type Op = Vec<String>;

fn op(words: &[&str]) -> Op {
    words.iter().map(|w| w.to_string()).collect()
}

fn hex(bytes: &[u8]) -> String {
    if bytes.is_empty() {
        return "-".into();
    }
    bytes.iter().fold(String::new(), |mut s, b| {
        write!(s, "{b:02x}").unwrap();
        s
    })
}

fn quoted(text: &Option<String>) -> String {
    text.as_ref()
        .map_or("None".into(), |t| format!("Some(\"{t}\")"))
}

/// A fuzzed text may have any character, and a line none that ends it.
fn printable(text: &str) -> String {
    text.bytes()
        .map(|b| match b {
            b' '..=b'~' => (b as char).to_string(),
            _ => format!("<{b:02x}>"),
        })
        .collect()
}

fn unhex(s: &str) -> Vec<u8> {
    if s == "-" {
        return vec![];
    }
    (0..s.len() / 2)
        .map(|i| u8::from_str_radix(&s[2 * i..2 * i + 2], 16).unwrap())
        .collect()
}

fn opt(s: &str) -> Option<String> {
    match s {
        "-" => None,
        "''" => Some(String::new()),
        s => Some(s.to_string()),
    }
}

fn name(s: &str) -> Option<String> {
    opt(s)
}

fn failure(parts: &str) -> TerminalFailure {
    let p: Vec<&str> = parts.split(':').collect();
    TerminalFailure {
        code: p[0].parse().unwrap(),
        message: p[1].to_string(),
        metadata: if p.len() > 2 {
            vec![(p[2].to_string(), p[3].to_string())]
        } else {
            vec![]
        },
    }
}

/// `s:<hex>` or `f:<code>:<message>[:<key>:<value>]`
fn value(s: &str) -> NonEmptyValue {
    match s.split_once(':').unwrap() {
        ("s", v) => NonEmptyValue::Success(unhex(v).into()),
        (_, f) => NonEmptyValue::Failure(failure(f)),
    }
}

fn payload_options(s: &str) -> PayloadOptions {
    if s == "1" {
        PayloadOptions::unstable_serialization()
    } else {
        PayloadOptions::default()
    }
}

/// `17`, or a letter for the combinator and the children in parentheses.
fn future(s: &[u8], at: &mut usize) -> UnresolvedFuture {
    if s[*at].is_ascii_digit() {
        let mut n = 0;
        while *at < s.len() && s[*at].is_ascii_digit() {
            n = n * 10 + (s[*at] - b'0') as u32;
            *at += 1;
        }
        return UnresolvedFuture::Single(n.into());
    }
    let kind = s[*at];
    *at += 2;
    let mut children = vec![];
    while s[*at] != b')' {
        children.push(future(s, at));
        if s[*at] == b',' {
            *at += 1;
        }
    }
    *at += 1;
    match kind {
        b'F' => UnresolvedFuture::FirstCompleted(children),
        b'A' => UnresolvedFuture::AllCompleted(children),
        b'S' => UnresolvedFuture::FirstSucceededOrAllFailed(children),
        b'R' => UnresolvedFuture::AllSucceededOrFirstFailed(children),
        _ => UnresolvedFuture::Unknown(children),
    }
}

fn target(w: &[String]) -> Target {
    Target {
        service: w[0].clone(),
        handler: w[1].clone(),
        key: opt(&w[2]),
        idempotency_key: opt(&w[3]),
        scope: opt(&w[4]),
        limit_key: opt(&w[5]),
        affinity: match w[6].as_str() {
            "0" => DeploymentAffinity::None,
            "1" => DeploymentAffinity::Preferred,
            _ => DeploymentAffinity::Required,
        },
        headers: opt(&w[7])
            .map(|h| {
                vec![Header {
                    key: h.into(),
                    value: "v".into(),
                }]
            })
            .unwrap_or_default(),
    }
}

/// `i:<id>`, `w:<name>:<key>:<scope>` or `r:<service>:<key>:<handler>:<idempotency key>:<scope>`
fn attach(s: &str) -> AttachInvocationTarget {
    let p: Vec<&str> = s.split(':').collect();
    match p[0] {
        "i" => AttachInvocationTarget::InvocationId(p[1].into()),
        "w" => AttachInvocationTarget::WorkflowId {
            name: p[1].into(),
            key: p[2].into(),
            scope: opt(p[3]),
        },
        _ => AttachInvocationTarget::IdempotencyId {
            service_name: p[1].into(),
            service_key: opt(p[2]),
            handler_name: p[3].into(),
            idempotency_key: p[4].into(),
            scope: opt(p[5]),
        },
    }
}

fn millis(s: &str) -> Option<Duration> {
    opt(s).map(|ms| Duration::from_millis(ms.parse().unwrap()))
}

/// `inf`, `none`, `fix:<interval>:<attempts>:<duration>:<pause>` or
/// `exp:<initial>:<factor>:<max interval>:<attempts>:<duration>:<pause>`
fn policy(s: &str) -> RetryPolicy {
    let p: Vec<&str> = s.split(':').collect();
    let on_max = |s: &str| {
        if s == "1" {
            OnMaxAttempts::Pause
        } else {
            OnMaxAttempts::FailAsTerminal
        }
    };
    let count = |s: &str| opt(s).map(|n| n.parse().unwrap());
    match p[0] {
        "inf" => RetryPolicy::Infinite,
        "none" => RetryPolicy::None,
        "fix" => RetryPolicy::FixedDelay {
            interval: millis(p[1]),
            max_attempts: count(p[2]),
            max_duration: millis(p[3]),
            on_max_attempts: on_max(p[4]),
        },
        _ => RetryPolicy::Exponential {
            initial_interval: millis(p[1]).unwrap(),
            factor: p[2].parse::<u32>().unwrap() as f32 / 4.0,
            max_interval: millis(p[3]),
            max_attempts: count(p[4]),
            max_duration: millis(p[5]),
            on_max_attempts: on_max(p[6]),
        },
    }
}

fn show_error(e: &Error) -> String {
    format!("E{} {}", e.code(), e.message())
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

fn h(s: &str) -> NotificationHandle {
    s.parse::<u32>().unwrap().into()
}

fn bit(b: bool) -> char {
    if b {
        't'
    } else {
        'f'
    }
}

fn new_vm(w: &Op) -> CoreVM {
    let n = |i: usize| w[i].parse::<usize>().unwrap();
    CoreVM::new(
        vec![(
            "content-type".to_string(),
            format!("application/vnd.restate.invocation.v{}", w[1]),
        )],
        VMOptions {
            implicit_cancellation: match n(2) {
                0 => ImplicitCancellationOption::Disabled,
                k => ImplicitCancellationOption::Enabled {
                    cancel_children_calls: k & 1 != 0,
                    cancel_children_one_way_calls: k & 2 != 0,
                },
            },
            non_determinism_checks: if n(3) == 1 {
                NonDeterministicChecksOption::Enabled
            } else {
                NonDeterministicChecksOption::PayloadChecksDisabled
            },
            awaiting_on_policy: match n(4) {
                0 => AwaitingOnPolicy::SendAlways,
                1 => AwaitingOnPolicy::DontSendWhenExecutingRun,
                _ => AwaitingOnPolicy::DontSend,
            },
            journal_mismatch_retry_behavior: match n(5) {
                0 => JournalMismatchRetryBehavior::Pause,
                1 => JournalMismatchRetryBehavior::FailTerminally,
                _ => JournalMismatchRetryBehavior::FollowRetryPolicy,
            },
            signal_delivery: if n(6) == 0 {
                SignalDelivery::Queued
            } else {
                SignalDelivery::Overwrite
            },
        },
    )
    .unwrap()
}

fn apply(vm: &mut CoreVM, w: &Op) -> String {
    match w[0].as_str() {
        "in" => bit(vm.notify_input(unhex(&w[1]).into())).to_string(),
        "close" => {
            vm.notify_input_closed();
            "ok".into()
        }
        "ready" => answer(vm.is_ready_to_execute(), |b| bit(b).to_string()),
        "state" => format!("{:?} {}", vm.state(), vm.last_command_index()),
        "input" => answer(vm.sys_input(), |i| {
            let headers: Vec<String> = i
                .headers
                .iter()
                .map(|h| format!("{}={}", h.key, h.value))
                .collect();
            printable(&format!(
                "{} {} [{}] [{}] {} {} {} {}",
                i.invocation_id,
                i.random_seed,
                i.key,
                headers.join(","),
                hex(&i.input),
                quoted(&i.scope),
                quoted(&i.limit_key),
                quoted(&i.idempotency_key)
            ))
        }),
        "get" => handle(vm.sys_state_get(w[1].clone(), name(&w[2]), payload_options(&w[3]))),
        "keys" => handle(vm.sys_state_get_keys(name(&w[1]))),
        "set" => unit(vm.sys_state_set(
            w[1].clone(),
            unhex(&w[2]).into(),
            name(&w[3]),
            payload_options(&w[4]),
        )),
        "clear" => unit(vm.sys_state_clear(w[1].clone(), name(&w[2]))),
        "clearall" => unit(vm.sys_state_clear_all(name(&w[1]))),
        "eget" => answer(vm.ephemeral_state_get(w[1].clone()), |i| {
            format!("e{}", u32::from(i))
        }),
        "etake" => answer(
            vm.take_ephemeral_notification(w[1].parse::<u32>().unwrap().into()),
            show_value,
        ),
        "sleep" => handle(vm.sys_sleep(
            name(&w[2]).unwrap_or_default(),
            millis(&w[1]).unwrap(),
            None,
        )),
        "call" => answer(
            vm.sys_call(
                target(&w[1..]),
                unhex(&w[9]).into(),
                name(&w[10]),
                payload_options(&w[11]),
            ),
            |c| {
                format!(
                    "c{} {}",
                    u32::from(c.invocation_id_notification_handle),
                    u32::from(c.call_notification_handle)
                )
            },
        ),
        "send" => handle(
            vm.sys_send(
                target(&w[1..]),
                unhex(&w[9]).into(),
                millis(&w[12]),
                name(&w[10]),
                payload_options(&w[11]),
            )
            .map(|s| s.invocation_id_notification_handle),
        ),
        "awk" => answer(vm.sys_awakeable(), |a| {
            format!("a{} {}", u32::from(a.handle), a.id)
        }),
        "awkdone" => {
            unit(vm.sys_complete_awakeable(w[1].clone(), value(&w[2]), payload_options(&w[3])))
        }
        "sig" => handle(vm.create_signal_handle(w[1].clone())),
        "sigdone" => unit(vm.sys_complete_signal(w[1].clone(), w[2].clone(), value(&w[3]))),
        "cancel" => unit(vm.sys_cancel_invocation(w[1].clone())),
        "pget" => handle(vm.sys_get_promise(w[1].clone())),
        "ppeek" => handle(vm.sys_peek_promise(w[1].clone())),
        "pdone" => {
            handle(vm.sys_complete_promise(w[1].clone(), value(&w[2]), payload_options(&w[3])))
        }
        "run" => answer(vm.sys_run(w[1].clone()), |r| {
            format!("r{} {}", u32::from(r.handle), bit(r.replayed))
        }),
        "prop" => {
            let result = match w[2].split_once(':').unwrap() {
                ("s", v) => RunExitResult::Success(unhex(v).into()),
                ("f", f) => RunExitResult::TerminalFailure(failure(f)),
                (_, f) => {
                    let f = failure(f);
                    RunExitResult::RetryableFailure {
                        attempt_duration: millis(&w[3]).unwrap(),
                        error: Error::new(f.code, f.message).with_metadata(f.metadata),
                    }
                }
            };
            unit(vm.propose_run_completion(h(&w[1]), result, policy(&w[4])))
        }
        "attach" => handle(vm.sys_attach_invocation(attach(&w[1]))),
        "output" => handle(vm.sys_get_invocation_output(attach(&w[1]))),
        "out" => unit(vm.sys_write_output(value(&w[1]), payload_options(&w[2]))),
        "end" => unit(vm.sys_end()),
        "await" => answer(vm.do_await(future(w[1].as_bytes(), &mut 0)), |r| match r {
            AwaitResponse::AnyCompleted => "any".into(),
            AwaitResponse::WaitingExternalProgress {
                waiting_input,
                waiting_run_proposal,
            } => format!("wait {}{}", bit(waiting_input), bit(waiting_run_proposal)),
            AwaitResponse::ExecuteRun(h) => format!("run {}", u32::from(h)),
            AwaitResponse::CancelSignalReceived => "cancel".into(),
            AwaitResponse::EphemeralNotificationReady(i) => format!("eph {}", u32::from(i)),
        }),
        "take" => answer(vm.take_notification(h(&w[1])), show_value),
        "done" => bit(vm.is_completed(h(&w[1]))).to_string(),
        "err" => {
            let ty = CommandType::Sleep;
            vm.notify_error(
                Error::new(w[1].parse::<u16>().unwrap(), w[2].clone())
                    .with_stacktrace("at line 1")
                    .with_should_pause(w[3] == "1"),
                match w[4].as_str() {
                    "last" => Some(CommandRelationship::Last),
                    "next" => Some(CommandRelationship::Next {
                        ty,
                        name: Some("nap".into()),
                    }),
                    "third" => Some(CommandRelationship::Specific {
                        command_index: 3,
                        ty,
                        name: None,
                    }),
                    _ => None,
                },
            );
            "ok".into()
        }
        other => panic!("unknown operation {other}"),
    }
}

fn frame(ty: u16, payload: &[u8]) -> Vec<u8> {
    let mut f = ty.to_be_bytes().to_vec();
    f.extend([0, 0]);
    f.extend((payload.len() as u32).to_be_bytes());
    f.extend(payload);
    f
}

/// What the runtime will answer to a command.
#[derive(Clone)]
struct Due {
    ty: MessageType,
    completion: u32,
}

/// What carries over to the attempts that follow.
#[derive(Default, Clone)]
struct Invocation {
    /// Frames after the start message.
    journal: Vec<Vec<u8>>,
    due: Vec<Due>,
    /// The operations of the handler, in order.
    handler: Vec<Op>,
    state: Vec<(String, String)>,
    partial: bool,
}

struct Attempt {
    rng: Rng,
    vm: CoreVM,
    log: String,
    invocation: Invocation,
    /// Handles there are.
    handles: Vec<u32>,
    executing: BTreeSet<u32>,
    /// Ephemeral commands whose result wasn't taken yet.
    ephemeral: Vec<u32>,
    closed_input: bool,
    over: bool,
    recording: bool,
    signals: u32,
    /// Acks of the runs proposed.
    acks: Vec<Vec<u8>>,
    /// What the last await that completed was about.
    awaited: Vec<u32>,
}

impl Attempt {
    fn act(&mut self, op: Op) -> String {
        let result = apply(&mut self.vm, &op);
        let out = self.vm.take_output();
        let result = result.replace('\n', "\\n").replace('\r', "\\r");
        writeln!(self.log, "{}\n= {}\n> {}", op.join(" "), result, hex(&out)).unwrap();
        self.observe(&op, &result);
        self.read_output(out);
        // A handler goes on after an await only once it completed: the others aren't its doing.
        let is_handlers = match op[0].as_str() {
            "in" | "close" | "ready" | "state" | "err" => false,
            "await" => result == "any" || result == "cancel",
            _ => true,
        };
        if self.recording && is_handlers {
            self.invocation.handler.push(op);
        }
        result
    }

    fn observe(&mut self, op: &Op, result: &str) {
        if result.starts_with('E') {
            self.over = true;
            return;
        }
        let words: Vec<&str> = result.split(' ').collect();
        match (result.as_bytes().first(), op[0].as_str()) {
            (_, "await") => {
                if result == "any" {
                    let handles = op[1].split(|c: char| !c.is_ascii_digit());
                    self.awaited = handles.filter_map(|n| n.parse().ok()).collect();
                }
                if words[0] == "run" {
                    let run = words[1].parse().unwrap();
                    self.executing.insert(run);
                }
            }
            (_, "prop") => {
                let run = op[1].parse().unwrap();
                self.executing.remove(&run);
            }
            (_, "etake") => {
                if result != "none" {
                    let taken = op[1].parse().unwrap();
                    self.ephemeral.retain(|&id| id != taken);
                }
            }
            (Some(b'e'), "eget") => self.ephemeral.push(result[1..].parse().unwrap()),
            (Some(b'h'), _) => self.handles.push(result[1..].parse().unwrap()),
            (Some(b'a'), "awk") => {
                self.handles.push(words[0][1..].parse().unwrap());
                self.signals += 1;
            }
            (Some(b'c'), "call") => {
                self.handles.push(words[0][1..].parse().unwrap());
                self.handles.push(words[1].parse().unwrap());
            }
            (Some(b'r'), "run") => {
                self.handles.push(words[0][1..].parse().unwrap());
            }
            (_, "end") => self.over = true,
            _ => {}
        }
    }

    /// Plays the runtime's part: stores commands, and notes what to answer.
    fn read_output(&mut self, out: Bytes) {
        let mut out = &out[..];
        while !out.is_empty() {
            let id = u16::from_be_bytes([out[0], out[1]]);
            let length = u32::from_be_bytes([out[4], out[5], out[6], out[7]]) as usize;
            let payload = &out[8..8 + length];
            out = &out[8 + length..];
            let ty = MessageType::try_from(id).unwrap();
            let mut due = |ty, completion| self.invocation.due.push(Due { ty, completion });
            macro_rules! completable {
                ($message:ident, $answer:ident) => {{
                    let m = pb::$message::decode(payload).unwrap();
                    due(MessageType::$answer, m.result_completion_id);
                }};
            }
            match ty {
                MessageType::GetLazyStateCommand => {
                    completable!(
                        GetLazyStateCommandMessage,
                        GetLazyStateCompletionNotification
                    )
                }
                MessageType::GetLazyStateKeysCommand => completable!(
                    GetLazyStateKeysCommandMessage,
                    GetLazyStateKeysCompletionNotification
                ),
                MessageType::GetPromiseCommand => {
                    completable!(GetPromiseCommandMessage, GetPromiseCompletionNotification)
                }
                MessageType::PeekPromiseCommand => {
                    completable!(PeekPromiseCommandMessage, PeekPromiseCompletionNotification)
                }
                MessageType::CompletePromiseCommand => completable!(
                    CompletePromiseCommandMessage,
                    CompletePromiseCompletionNotification
                ),
                MessageType::SleepCommand => {
                    completable!(SleepCommandMessage, SleepCompletionNotification)
                }
                MessageType::AttachInvocationCommand => completable!(
                    AttachInvocationCommandMessage,
                    AttachInvocationCompletionNotification
                ),
                MessageType::GetInvocationOutputCommand => completable!(
                    GetInvocationOutputCommandMessage,
                    GetInvocationOutputCompletionNotification
                ),
                MessageType::CallCommand => {
                    let m = pb::CallCommandMessage::decode(payload).unwrap();
                    due(
                        MessageType::CallInvocationIdCompletionNotification,
                        m.invocation_id_notification_idx,
                    );
                    due(
                        MessageType::CallCompletionNotification,
                        m.result_completion_id,
                    );
                }
                MessageType::OneWayCallCommand => {
                    let m = pb::OneWayCallCommandMessage::decode(payload).unwrap();
                    due(
                        MessageType::CallInvocationIdCompletionNotification,
                        m.invocation_id_notification_idx,
                    );
                }
                MessageType::ProposeRunCompletion => {
                    let m = pb::ProposeRunCompletionMessage::decode(payload).unwrap();
                    self.store_run(m);
                }
                MessageType::GetStateEphemeralCommand => {
                    let m = pb::GetStateEphemeralCommandMessage::decode(payload).unwrap();
                    due(
                        MessageType::GetStateEphemeralNotification,
                        m.ephemeral_completion_id,
                    );
                }
                MessageType::End | MessageType::Error | MessageType::Suspension => self.over = true,
                _ => {}
            }
            if ty.is_command() {
                self.invocation.journal.push(frame(id, payload));
            }
        }
    }

    fn store_run(&mut self, m: pb::ProposeRunCompletionMessage) {
        use pb::propose_run_completion_message::Result as Proposed;
        let result = match m.result.unwrap() {
            Proposed::Value(v) => pb::notification_template::Result::Value(v.into()),
            Proposed::Failure(f) => pb::notification_template::Result::Failure(f),
        };
        let stored = frame(
            MessageType::RunCompletionNotification.into(),
            &pb::NotificationTemplate {
                id: Some(pb::notification_template::Id::CompletionId(
                    m.result_completion_id,
                )),
                result: Some(result),
            }
            .encode_to_vec(),
        );
        self.invocation.journal.push(stored);
        let answer = frame(
            MessageType::ProposeRunCompletionAck.into(),
            &pb::ProposeRunCompletionAckMessage {
                completion_id: m.result_completion_id,
            }
            .encode_to_vec(),
        );
        self.acks.push(answer);
    }
}

fn notification(
    ty: MessageType,
    id: pb::notification_template::Id,
    result: pb::notification_template::Result,
) -> Vec<u8> {
    let payload = pb::NotificationTemplate {
        id: Some(id),
        result: Some(result),
    }
    .encode_to_vec();
    frame(ty.into(), &payload)
}

fn some_failure(rng: &mut Rng) -> pb::Failure {
    pb::Failure {
        code: *rng.pick(&[409, 500, 500 + (1 << 16)]),
        message: "no".into(),
        metadata: if rng.percent(20) {
            vec![pb::FailureMetadata {
                key: "k".into(),
                value: "v".into(),
            }]
        } else {
            vec![]
        },
    }
}

fn some_bytes(rng: &mut Rng) -> Vec<u8> {
    rng.pick(&[&b""[..], b"1", b"hello", &[0xff, 0, 10, 34], b"\"quoted\""])
        .to_vec()
}

fn some_value(rng: &mut Rng) -> String {
    match rng.below(10) {
        0 => "f:409:conflict:k:v".into(),
        1 | 2 => "f:500:broken".into(),
        _ => format!("s:{}", hex(&some_bytes(rng))),
    }
}

/// A result nobody waits for, or of another kind than expected, or an ack of anything.
fn anything(a: &mut Attempt) -> Vec<u8> {
    use pb::notification_template::{Id, Result as R};
    let completion_id = a.rng.below(a.handles.len() + 3) as u32;
    if a.rng.percent(10) {
        let ack = pb::ProposeRunCompletionAckMessage { completion_id };
        return frame(
            MessageType::ProposeRunCompletionAck.into(),
            &ack.encode_to_vec(),
        );
    }
    let id = match a.rng.below(6) {
        0..=3 => Id::CompletionId(completion_id),
        4 => Id::SignalId(a.rng.below(22) as u32),
        _ => Id::SignalName("".into()),
    };
    let ty = *a.rng.pick(&[
        MessageType::SleepCompletionNotification,
        MessageType::CallCompletionNotification,
        MessageType::CallInvocationIdCompletionNotification,
        MessageType::GetLazyStateCompletionNotification,
        MessageType::RunCompletionNotification,
        MessageType::SignalNotification,
    ]);
    let result = match a.rng.below(6) {
        0 => R::Void(Default::default()),
        1 => R::Failure(some_failure(&mut a.rng)),
        2 => R::InvocationId("inv_q".into()),
        3 => R::StateKeys(pb::StateKeys {
            keys: vec!["q".into()],
        }),
        _ => R::Value(Bytes::from(some_bytes(&mut a.rng)).into()),
    };
    let sent = notification(ty, id, result);
    if a.rng.percent(60) {
        a.invocation.journal.push(sent.clone());
    }
    sent
}

/// Changes a byte or two, or loses them.
fn corrupt(rng: &mut Rng, bytes: &mut Vec<u8>) {
    for _ in 0..1 + rng.below(2) {
        let i = rng.below(bytes.len());
        match rng.below(3) {
            0 => bytes[i] ^= 1 << rng.below(8),
            1 => bytes[i] = rng.below(256) as u8,
            _ => {
                bytes.remove(i);
            }
        }
    }
}

/// Answers the runtime owes, one of them picked at random.
fn some_answer(a: &mut Attempt) -> Option<Vec<u8>> {
    use pb::notification_template::{Id, Result as R};
    if !a.acks.is_empty() && a.rng.percent(60) {
        return Some(a.acks.remove(0));
    }
    // Whatever for whatever, now and then.
    if a.rng.percent(4) {
        return Some(anything(a));
    }
    // What no runtime should send: something twice, a second start, or the result of another command.
    if a.rng.percent(1) && !a.invocation.journal.is_empty() {
        let any = a.rng.below(a.invocation.journal.len());
        return Some(match a.rng.below(4) {
            0 => frame(MessageType::Start.into(), b""),
            1 => notification(
                MessageType::SleepCompletionNotification,
                Id::CompletionId(1 + a.rng.below(a.handles.len()) as u32),
                R::Void(Default::default()),
            ),
            _ => a.invocation.journal[any].clone(),
        });
    }
    if a.rng.percent(12) {
        let id = match a.rng.below(8) {
            0..=2 => Id::SignalId(1),
            3..=5 => Id::SignalId(17 + a.rng.below(a.signals as usize + 1) as u32),
            _ => Id::SignalName(a.rng.pick(&["x", "y"]).to_string()),
        };
        let result = match a.rng.below(4) {
            0 => R::Void(Default::default()),
            1 => R::Failure(some_failure(&mut a.rng)),
            _ => R::Value(Bytes::from(some_bytes(&mut a.rng)).into()),
        };
        let f = notification(MessageType::SignalNotification, id, result);
        a.invocation.journal.push(f.clone());
        return Some(f);
    }
    if a.invocation.due.is_empty() {
        return None;
    }
    let i = a.rng.below(a.invocation.due.len());
    let due = a.invocation.due.remove(i);
    if due.ty == MessageType::GetStateEphemeralNotification {
        use pb::get_state_ephemeral_notification_message::Result as E;
        let message = pb::GetStateEphemeralNotificationMessage {
            ephemeral_completion_id: due.completion,
            result: Some(if a.rng.percent(50) {
                E::Void(Default::default())
            } else {
                E::Value(Bytes::from(some_bytes(&mut a.rng)).into())
            }),
        };
        return Some(frame(due.ty.into(), &message.encode_to_vec()));
    }
    let result = match due.ty {
        MessageType::CallInvocationIdCompletionNotification => {
            R::InvocationId(format!("inv_{}", due.completion))
        }
        MessageType::SleepCompletionNotification => R::Void(Default::default()),
        MessageType::GetLazyStateKeysCompletionNotification => R::StateKeys(pb::StateKeys {
            keys: vec!["a".into(), Bytes::from_static(b"\xffz")],
        }),
        _ => match a.rng.below(4) {
            0 => R::Void(Default::default()),
            1 => R::Failure(some_failure(&mut a.rng)),
            _ => R::Value(Bytes::from(some_bytes(&mut a.rng)).into()),
        },
    };
    let f = notification(due.ty, Id::CompletionId(due.completion), result);
    a.invocation.journal.push(f.clone());
    Some(f)
}

/// The same operation with another key, name, target or the like.
fn with_other_field(rng: &mut Rng, o: &Op) -> Op {
    let mut o = o.clone();
    let fields: &[usize] = match o[0].as_str() {
        "get" | "clear" | "sigdone" => &[1, 2],
        "set" => &[1, 3],
        "keys" | "clearall" | "awkdone" | "cancel" | "pget" | "ppeek" | "pdone" | "run" => &[1],
        "sleep" => &[2],
        "call" | "send" => &[1, 2, 3, 4, 5, 6, 7, 8, 10],
        "attach" | "output" => {
            o[1] = some_attach(rng);
            return o;
        }
        _ => return o,
    };
    let i = *rng.pick(fields);
    o[i] = match (o[0].as_str(), i) {
        ("call" | "send", 7 | 8) => some_target(rng)[i - 1].clone(),
        _ => "other".into(),
    };
    o
}

/// The same operation on another payload, if it has one.
fn with_other_payload(o: &Op) -> Op {
    let mut o = o.clone();
    match o[0].as_str() {
        "set" | "awkdone" | "pdone" => o[2] = other(&o[2]),
        "sigdone" => o[3] = other(&o[3]),
        "out" => o[1] = other(&o[1]),
        "call" | "send" => o[9] = other(&o[9]),
        _ => {}
    }
    o
}

fn other(payload: &str) -> String {
    match payload {
        p if p.starts_with("s:") => "s:6f74686572".into(),
        p if p.starts_with("f:") => "f:500:other".into(),
        _ => "6f74686572".into(),
    }
}

fn some_future(a: &mut Attempt, depth: usize) -> String {
    if a.rng.percent(1) {
        return a.rng.pick(&["1", "900", "4294967295"]).to_string();
    }
    if depth == 0 || a.rng.percent(45) {
        let from_end = a.rng.below(a.handles.len().min(6));
        return a.handles[a.handles.len() - 1 - from_end].to_string();
    }
    let n = a.rng.below(4);
    let children: Vec<String> = (0..n).map(|_| some_future(a, depth - 1)).collect();
    format!(
        "{}({})",
        a.rng.pick(&["F", "A", "S", "R", "U"]),
        children.join(",")
    )
}

fn some_target(rng: &mut Rng) -> Vec<String> {
    //
    let scoped = rng.percent(30);
    op(&[
        rng.pick(&["Svc", "Other"]),
        "run",
        rng.pick(&["-", "key"]),
        if rng.percent(2) {
            "''"
        } else {
            *rng.pick(&["-", "-", "idem"])
        },
        if !scoped {
            "-"
        } else if rng.percent(3) {
            "''"
        } else {
            "tenant"
        },
        if !scoped {
            "-"
        } else if rng.percent(3) {
            "''"
        } else {
            *rng.pick(&["-", "limit"])
        },
        rng.pick(&["0", "1", "2"]),
        rng.pick(&["-", "h"]),
    ])
}

fn some_attach(rng: &mut Rng) -> String {
    let scope = if rng.percent(30) {
        if rng.percent(4) {
            "''"
        } else {
            "tenant"
        }
    } else {
        "-"
    };
    match rng.below(3) {
        0 => "i:inv_9".into(),
        1 => format!("w:Flow:id:{scope}"),
        _ => format!("r:Svc:{}:run:idem:{scope}", rng.pick(&["-", "key"])),
    }
}

fn some_policy(rng: &mut Rng) -> String {
    let pause = if rng.percent(20) { 1 } else { 0 };
    if rng.percent(20) {
        let ms = [
            "0",
            "1",
            "3",
            "4294967296",
            "9007199254740993",
            "9223372036854775807",
            "18446744073709551615",
        ];
        let factors = ["0", "1", "3", "5", "7", "400000", "4294967295"];
        let attempts = ["-", "0", "1", "3", "4294967294", "4294967295"];
        let (max, within) = (
            if rng.percent(50) { "-" } else { *rng.pick(&ms) },
            if rng.percent(60) { "-" } else { *rng.pick(&ms) },
        );
        return format!(
            "exp:{}:{}:{max}:{}:{within}:{pause}",
            rng.pick(&ms),
            rng.pick(&factors),
            rng.pick(&attempts)
        );
    }
    let limit = |rng: &mut Rng| rng.pick(&["-", "1", "2", "5"]).to_string();
    match rng.below(5) {
        0 => "inf".into(),
        1 => "none".into(),
        2 => format!(
            "fix:{}:{}:{}:{pause}",
            rng.pick(&["-", "100"]),
            limit(rng),
            rng.pick(&["-", "50", "5000"])
        ),
        _ => format!(
            "exp:{}:{}:{}:{}:{}:{pause}",
            rng.pick(&["10", "333", "100000"]),
            rng.pick(&["2", "5", "8", "400"]),
            rng.pick(&["-", "1000"]),
            limit(rng),
            rng.pick(&["-", "50", "5000"])
        ),
    }
}

fn some_op(a: &mut Attempt) -> Op {
    let known = !a.handles.is_empty();
    let unstable = if a.rng.percent(10) { "1" } else { "0" };
    let label = *a.rng.pick(&["-", "-", "step"]);
    let key = *a.rng.pick(&["a", "b", "c"]);
    let bytes = hex(&some_bytes(&mut a.rng));
    let outcome = some_value(&mut a.rng);
    loop {
        // Runs mostly end, and what completed is mostly taken.
        let next = match a.rng.below(100) {
            0..=14 if !a.executing.is_empty() => 48,
            15..=34 if !a.awaited.is_empty() => 75,
            _ => a.rng.below(100),
        };
        return match next {
            0..=4 => op(&["get", key, label, unstable]),
            5..=6 => op(&["keys", label]),
            7..=10 => op(&["set", key, &bytes, label, unstable]),
            11..=12 => op(&["clear", key, label]),
            13 => op(&["clearall", label]),
            14..=16 if a.ephemeral.len() < 3 => op(&["eget", key]),
            17..=19 if !a.ephemeral.is_empty() => {
                let id = a.rng.pick(&a.ephemeral).to_string();
                op(&["etake", &id])
            }
            20..=22 => op(&["sleep", &(1000 + a.rng.below(100)).to_string(), label]),
            23..=27 => {
                let mut o = op(&["call"]);
                o.extend(some_target(&mut a.rng));
                o.extend(op(&[&bytes, label, unstable]));
                o
            }
            28..=30 => {
                let mut o = op(&["send"]);
                o.extend(some_target(&mut a.rng));
                o.extend(op(&[&bytes, label, unstable, a.rng.pick(&["-", "77"])]));
                o
            }
            31..=33 => op(&["awk"]),
            34 => op(&["awkdone", "sign_1abc", &outcome, unstable]),
            35..=37 => op(&["sig", a.rng.pick(&["x", "y"])]),
            38 => op(&["sigdone", "inv_9", "x", &outcome]),
            39 => op(&["cancel", "inv_9"]),
            40 => op(&["pget", key]),
            41 => op(&["ppeek", key]),
            42 => op(&["pdone", key, &outcome, unstable]),
            43..=47 => op(&["run", a.rng.pick(&["side", "side", "step", ""])]),
            48..=55 if !a.executing.is_empty() => {
                let running: Vec<u32> = a.executing.iter().copied().collect();
                let run = a.rng.pick(&running).to_string();
                let result = match a.rng.below(8) {
                    0 | 1 => format!("r:500:flaky{}", if a.rng.percent(20) { ":k:v" } else { "" }),
                    _ => outcome,
                };
                let policy = some_policy(&mut a.rng);
                op(&[
                    "prop",
                    &run,
                    &result,
                    a.rng.pick(&["0", "20", "900", "18446744073709551615"]),
                    &policy,
                ])
            }
            56 => op(&["attach", &some_attach(&mut a.rng)]),
            57 => op(&["output", &some_attach(&mut a.rng)]),
            58 if a.rng.percent(50) => op(&["out", &outcome, unstable]),
            59 if a.rng.percent(25) => op(&["end"]),
            60..=74 if known => {
                let future = some_future(a, 3);
                op(&["await", &future])
            }
            75..=79 if known => {
                let of = if a.awaited.is_empty() || a.rng.percent(10) {
                    &a.handles
                } else {
                    &a.awaited
                };
                op(&["take", &a.rng.pick(of).to_string()])
            }
            80..=81 if known => op(&["done", &a.handles[a.handles.len() - 1].to_string()]),
            82 => op(&["state"]),
            83 if a.rng.percent(20) => op(&[
                "err",
                "500",
                "oops",
                if a.rng.percent(50) { "1" } else { "0" },
                a.rng.pick(&["last", "next", "third", "-"]),
            ]),
            84 if a.rng.percent(30) && !a.closed_input => {
                a.closed_input = true;
                op(&["close"])
            }
            85..=99 if !a.closed_input => match some_answer(a) {
                Some(f) => op(&["in", &hex(&f)]),
                None => continue,
            },
            _ => continue,
        };
    }
}

fn start(a: &mut Attempt) -> Vec<u8> {
    let message = pb::StartMessage {
        id: Bytes::from_static(b"\x01inv"),
        debug_id: "inv_1".into(),
        known_entries: a.invocation.journal.len() as u32,
        state_map: a
            .invocation
            .state
            .iter()
            .map(|(k, v)| pb::start_message::StateEntry {
                key: k.clone().into(),
                value: v.clone().into(),
            })
            .collect(),
        partial_state: a.invocation.partial,
        key: "obj".into(),
        retry_count_since_last_stored_entry: *a.rng.pick(&[
            0,
            0,
            1,
            1,
            2,
            2,
            31,
            u32::MAX - 1,
            u32::MAX,
        ]),
        duration_since_last_stored_entry: *a.rng.pick(&[0, 0, 777, 777, 1 << 33, u64::MAX]),
        random_seed: 42,
        scope: a.rng.percent(20).then(|| "tenant".into()),
        limit_key: a.rng.percent(20).then(|| "limit".into()),
        idempotency_key: a.rng.percent(20).then(|| "idem".into()),
    };
    frame(MessageType::Start.into(), &message.encode_to_vec())
}

/// Runs one attempt, and gives back its log and what the next one starts from.
fn attempt(seed: u64, invocation: Invocation, config: Op) -> (String, Invocation, u64) {
    let mut rng = Rng(seed);
    let replayed: Vec<Op> = invocation.handler.clone();
    let mut a = Attempt {
        vm: new_vm(&config),
        log: format!("{}\n", config.join(" ")),
        invocation: Invocation {
            handler: vec![],
            ..invocation
        },
        handles: vec![1],
        executing: BTreeSet::new(),
        ephemeral: vec![],
        closed_input: false,
        over: false,
        recording: true,
        signals: 0,
        acks: vec![],
        awaited: vec![],
        rng: Rng(rng.next()),
    };
    // Ephemeral commands and the runs executing end with the attempt.
    a.invocation
        .due
        .retain(|d| d.ty != MessageType::GetStateEphemeralNotification);

    let mut wire = start(&mut a);
    for f in &a.invocation.journal {
        wire.extend(f);
    }
    if rng.percent(4) {
        corrupt(&mut rng, &mut wire);
    }
    if rng.percent(3) {
        // Something is missing, or isn't what it should be.
        match rng.below(3) {
            0 => wire.truncate(wire.len() - 3),
            1 => wire.extend(frame(0x0123, b"")),
            _ => wire.extend(frame(MessageType::End.into(), b"")),
        }
    }
    let mut rest = &wire[..];
    while !rest.is_empty() {
        let n = if rng.percent(50) {
            rest.len()
        } else {
            1 + rng.below(rest.len())
        };
        let _ = a.act(op(&["in", &hex(&rest[..n])]));
        rest = &rest[n..];
    }
    a.act(op(&["ready"]));
    if rng.percent(20) {
        a.closed_input = true;
        a.act(op(&["close"]));
    }
    let changed_at = if rng.percent(25) {
        rng.below(replayed.len() + 1)
    } else {
        usize::MAX
    };
    if replayed.is_empty() {
        a.act(op(&["input"]));
    }
    for (i, o) in replayed.into_iter().enumerate() {
        if a.over {
            break;
        }
        if i == changed_at {
            // The code changed: something is gone, new, serialized otherwise, or ends early.
            match rng.below(12) {
                8.. => {
                    a.act(with_other_field(&mut rng, &o));
                    continue;
                }
                0..=2 => continue,
                3 => {
                    a.act(op(&["end"]));
                }
                4 | 5 => {
                    a.act(with_other_payload(&o));
                    continue;
                }
                _ => {
                    let extra = some_op(&mut a);
                    if !matches!(extra[0].as_str(), "in" | "close") {
                        a.act(extra);
                    }
                }
            }
        }
        match o[0].as_str() {
            // The run may have been executed by an earlier attempt.
            "prop" if !a.executing.contains(&o[1].parse().unwrap()) => continue,
            "eget" | "etake" if a.vm.state() != State::Processing => continue,
            _ => {}
        }
        a.act(o);
    }
    let steps = 5 + rng.below(30);
    for _ in 0..steps {
        if a.over {
            break;
        }
        let o = some_op(&mut a);
        a.act(o);
    }
    // What a VM that is done, or failed, still answers.
    a.recording = false;
    for _ in 0..rng.below(4) {
        let o = some_op(&mut a);
        a.act(o);
    }
    a.act(op(&["state"]));
    (a.log, a.invocation, rng.next())
}

/// What the VM makes of scripts that somebody else wrote: see `mangle.py`. A script ends where the VM panics.
fn replay() {
    let text = std::io::read_to_string(std::io::stdin()).unwrap();
    let (mut scripts, mut panics) = (0, 0);
    for script in text.split("\n\n").filter(|s| !s.trim().is_empty()) {
        let mut steps = script
            .trim()
            .lines()
            .map(|l| l.split(' ').map(String::from).collect::<Op>());
        let config = steps.next().unwrap();
        let log = std::cell::RefCell::new(format!("{}\n", config.join(" ")));
        let ran = catch_unwind(AssertUnwindSafe(|| {
            let mut vm = new_vm(&config);
            for step in steps {
                let came = apply(&mut vm, &step)
                    .replace('\n', "\\n")
                    .replace('\r', "\\r");
                let written = hex(&vm.take_output());
                writeln!(log.borrow_mut(), "{}\n= {came}\n> {written}", step.join(" ")).unwrap();
            }
        }));
        scripts += 1;
        panics += usize::from(ran.is_err());
        println!("{}", log.borrow());
    }
    eprintln!("{scripts} scripts with mistakes in them, {panics} end where the Rust VM panics");
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args[1] == "replay" {
        std::panic::set_hook(Box::new(|_| {}));
        return replay();
    }
    let mut rng = Rng(args[1]
        .parse::<u64>()
        .unwrap()
        .wrapping_mul(0x9E3779B97F4A7C15)
        | 1);
    let scripts: usize = args[2].parse().unwrap();
    std::panic::set_hook(Box::new(|_| {}));
    let (mut written, mut panics) = (0, 0);
    while written < scripts {
        let config = op(&[
            "new",
            rng.pick(&["9", "9", "8", "7"]),
            rng.pick(&["0", "1", "2", "3"]),
            rng.pick(&["1", "1", "0"]),
            rng.pick(&["0", "1", "1", "2"]),
            rng.pick(&["0", "1", "2"]),
            rng.pick(&["0", "1"]),
        ]);
        let mut invocation = Invocation {
            journal: vec![{
                let input = pb::InputCommandMessage {
                    value: Some(Bytes::from_static(b"in").into()),
                    headers: vec![pb::Header {
                        key: "x".into(),
                        value: "y".into(),
                    }],
                    ..Default::default()
                };
                frame(MessageType::InputCommand.into(), &input.encode_to_vec())
            }],
            state: if rng.percent(60) {
                vec![("a".into(), "1".into()), ("c".into(), "3".into())]
            } else {
                vec![]
            },
            partial: rng.percent(50),
            ..Default::default()
        };
        let mut seed = rng.next() | 1;
        for _ in 0..1 + rng.below(4) {
            let from = invocation.clone();
            // The Rust VM panics when the SDK breaks its contract: nothing to compare with.
            match catch_unwind(AssertUnwindSafe(|| attempt(seed, from, config.clone()))) {
                Ok((log, next, next_seed)) => {
                    println!("{log}");
                    written += 1;
                    invocation = next;
                    seed = next_seed | 1;
                }
                Err(_) => {
                    panics += 1;
                    break;
                }
            }
        }
    }
    eprintln!("{written} scripts, {panics} panics of the Rust VM left out");
}
