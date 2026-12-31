//! Writes the corpus of `restate/recovery/differential_tests.blood`: random attempts of random handlers,
//! with what the Rust VM of the explicit recovery protocol answered to every call, its state after
//! it, and every byte it wrote.
//!
//!     cargo run --release --bin recovery -- <seed> <scripts> > ../restate/recovery/differential.corpus
//!
//! The generator plays the runtime too: it reads what the VM wrote and answers it, mostly right.

use bytes::Bytes;
use prost::Message;
use restate_sdk_shared_core::explicit_recovery::commit::{begin_commit, end_commit};
use restate_sdk_shared_core::explicit_recovery::*;
use restate_sdk_shared_core::service_protocol::explicit_recovery::{
    messages as pb, messages::RestateMessage, Decoder, MessageType,
};
use restate_sdk_shared_core::*;
use std::fmt::Write;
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
    fn pick<'a>(&mut self, of: &[&'a str]) -> &'a str {
        of[self.below(of.len())]
    }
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

fn unhex(s: &str) -> Vec<u8> {
    if s == "-" {
        return vec![];
    }
    (0..s.len() / 2)
        .map(|i| u8::from_str_radix(&s[2 * i..2 * i + 2], 16).unwrap())
        .collect()
}

/// `-` is nothing, `''` is an empty string.
fn opt(s: &str) -> Option<String> {
    match s {
        "-" => None,
        "''" => Some(String::new()),
        s => Some(s.to_string()),
    }
}

fn text(s: &str) -> String {
    opt(s).unwrap_or_default()
}

/// `s:<hex>` or `f:<code>:<message>[:<key>:<value>]`
fn value(s: &str) -> NonEmptyValue {
    let p: Vec<&str> = s.split(':').collect();
    if p[0] == "s" {
        return NonEmptyValue::Success(unhex(p[1]).into());
    }
    NonEmptyValue::Failure(TerminalFailure {
        code: p[1].parse().unwrap(),
        message: text(p[2]),
        metadata: p[3..]
            .chunks(2)
            .map(|kv| (text(kv[0]), text(kv[1])))
            .collect(),
    })
}

fn optional_value(s: &str) -> Option<NonEmptyValue> {
    (s != "-").then(|| value(s))
}

fn span(s: &str) -> Option<SpanId> {
    (s != "-").then(|| s.parse::<u32>().unwrap().try_into().unwrap())
}

fn scope(s: &str) -> StateScope {
    match s {
        "uo" => StateScope::UserObject,
        "so" => StateScope::SystemObject,
        "ui" => StateScope::UserInvocation,
        _ => StateScope::SystemInvocation,
    }
}

/// `<name>:<parent span>:<record level>`
fn options(s: &str) -> ActionOptions {
    let p: Vec<&str> = s.split(':').collect();
    let mut o = ActionOptions::default();
    o.name = opt(p[0]);
    o.parent_span = span(p[1]);
    o.recorded(match p[2] {
        "0" => RecordLevel::Default,
        "1" => RecordLevel::None,
        "2" => RecordLevel::Summary,
        _ => RecordLevel::Full,
    })
}

fn target(w: &[&str]) -> Target {
    Target {
        service: text(w[0]),
        handler: text(w[1]),
        key: opt(w[2]),
        idempotency_key: opt(w[3]),
        scope: opt(w[4]),
        limit_key: opt(w[5]),
        headers: if w[6] == "-" {
            vec![]
        } else {
            let (k, v) = w[6].split_once('=').unwrap();
            vec![Header {
                key: k.to_string().into(),
                value: v.to_string().into(),
            }]
        },
        affinity: Default::default(),
    }
}

fn attach(s: &str) -> AttachInvocationTarget {
    let p: Vec<&str> = s.split(':').collect();
    match p[0] {
        "i" => AttachInvocationTarget::InvocationId(text(p[1])),
        "w" => AttachInvocationTarget::WorkflowId {
            name: text(p[1]),
            key: text(p[2]),
            scope: opt(p[3]),
        },
        _ => AttachInvocationTarget::IdempotencyId {
            service_name: text(p[1]),
            service_key: opt(p[2]),
            handler_name: text(p[3]),
            idempotency_key: text(p[4]),
            scope: opt(p[5]),
        },
    }
}

fn invoke_at(s: &str) -> Option<Duration> {
    match s {
        "-" => None,
        "max" => Some(Duration::MAX),
        s => Some(Duration::from_millis(s.parse().unwrap())),
    }
}

fn h(handle: NotificationHandle) -> String {
    format!("h{}", u32::from(handle))
}

fn oh(handle: Option<NotificationHandle>) -> String {
    handle.map_or("none".into(), h)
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

fn show_input(i: &explicit_recovery::Input) -> String {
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

fn ok(_: ()) -> String {
    "ok".into()
}

/// Runs a line of the corpus.
fn call(vm: &mut CoreExplicitRecoveryVM, line: &str) -> VMResult<String> {
    let w: Vec<&str> = line.split(' ').collect();
    let want = *w.last().unwrap() == "1";
    Ok(match w[0] {
        "in" => ok(vm.notify_input(unhex(w[1]).into())),
        "close" => ok(vm.notify_input_closed()),
        "ready" => vm.is_ready_to_execute()?.to_string(),
        "feature" => vm.is_feature_supported(w[1].parse().unwrap()).to_string(),
        "input" => show_input(&vm.get_input()?),
        "take" => vm.take_next_notification()?.map_or("none".into(), |n| {
            format!("{} {}", h(n.handle), show_value(&n.value))
        }),
        "get" => h(vm.cmd_state_get(scope(w[1]), text(w[2]), options(w[3]))?),
        "keys" => h(vm.cmd_state_get_keys(scope(w[1]), options(w[2]))?),
        "set" => {
            let value = unhex(w[3]).into();
            oh(vm.cmd_state_set(scope(w[1]), text(w[2]), value, options(w[4]), want)?)
        }
        "clear" => oh(vm.cmd_state_clear(scope(w[1]), text(w[2]), options(w[3]), want)?),
        "clearall" => oh(vm.cmd_state_clear_all(scope(w[1]), options(w[2]), want)?),
        "call" => {
            let input = unhex(w[8]).into();
            let c = vm.cmd_call(target(&w[1..]), input, invoke_at(w[9]), options(w[10]))?;
            let id = h(c.invocation_id_notification_handle);
            format!("{id} {}", h(c.call_notification_handle))
        }
        "send" => {
            let input = unhex(w[8]).into();
            let s = vm.cmd_send(target(&w[1..]), input, invoke_at(w[9]), options(w[10]))?;
            h(s.invocation_id_notification_handle)
        }
        "attach" => h(vm.cmd_attach_invocation(attach(w[1]), options(w[2]))?),
        "cancel" => oh(vm.cmd_cancel_invocation(text(w[1]), options(w[2]), want)?),
        "sigread" => h(vm.cmd_signal_read(text(w[1]), w[2].parse().unwrap(), options(w[3]))?),
        "sigsend" => {
            let value = optional_value(w[3]);
            oh(vm.cmd_signal_send(text(w[1]), text(w[2]), value, options(w[4]), want)?)
        }
        "flush" => h(vm.cmd_flush(options(w[1]))?),
        "gstart" => ok(vm.atomic_group_start()?),
        "gend" => oh(vm.atomic_group_end(options(w[1]), want)?),
        "gabort" => {
            let handles: Vec<String> = vm.atomic_group_abort()?.into_iter().map(h).collect();
            format!("[{}]", handles.join(","))
        }
        "span" => format!("{}", u32::from(vm.span_start(text(w[1]), span(w[2]))?)),
        "spanend" => ok(vm.span_end(span(w[1]).unwrap(), optional_value(w[2]))?),
        "beat" => ok(vm.heartbeat()?),
        "commit" => {
            let put = |k: &str, v: &str| (k.to_string(), Bytes::from(v.to_string()));
            let puts = vec![put("p1", "0123456789"), put("p2", "abc"), put("p3", "")];
            let head = Bytes::from_static(b"3");
            let budget = w[2].parse().unwrap();
            ok(begin_commit(
                vm,
                scope(w[1]),
                puts,
                &["old".into()],
                "head",
                head,
                budget,
            )?)
        }
        "endcommit" => h(end_commit(vm)?),
        "end" => ok(vm.end(value(w[1]))?),
        // code, message, stacktrace, delay, whether to pause, metadata
        "err" => {
            let mut e =
                Error::new(w[1].parse::<u16>().unwrap(), text(w[2])).with_stacktrace(text(w[3]));
            if w[4] != "-" {
                e = e.with_next_retry_delay_override(Duration::from_millis(w[4].parse().unwrap()));
            }
            e = e.with_should_pause(w[5] == "Pause");
            if let Some((k, v)) = w[6].split_once(':') {
                e = e.with_metadata([(k, v)]);
            }
            ok(vm.notify_error(e))
        }
        "missing" => ok(vm.notify_error(missing_features(&[3, 9]))),
        "shutdown" => ok(vm.shutdown()),
        other => panic!("{other}"),
    })
}

/// What a result the runtime owes is the result of.
#[derive(Clone, Copy, PartialEq)]
enum Owed {
    CallId,
    Action(MessageType),
}

/// What the generator knows of the attempt, as the runtime and as the SDK.
#[derive(Default)]
struct World {
    owed: Vec<(u32, Owed)>,
    first: u32,
    spans: u32,
    grouped: bool,
    /// Input that a chunk cut off.
    rest: Vec<u8>,
    cancelled: bool,
}

fn frame<M: RestateMessage>(m: M) -> Vec<u8> {
    let payload = m.encode_to_vec();
    let mut out = u16::from(M::ty()).to_be_bytes().to_vec();
    out.extend([0, 0]);
    out.extend((payload.len() as u32).to_be_bytes());
    out.extend(payload);
    out
}

fn pb_value(s: &str) -> pb::Value {
    pb::Value {
        content: Bytes::from(s.to_string()),
    }
}

fn pb_failure(rng: &mut Rng) -> pb::Failure {
    pb::Failure {
        code: [400, 500, 65535, 65536, 0][rng.below(5)],
        message: rng.pick(&["boom", "", "née"]).into(),
        metadata: if rng.percent(40) {
            vec![pb::FailureMetadata {
                key: "k".into(),
                value: "v".into(),
            }]
        } else {
            vec![]
        },
    }
}

fn start(rng: &mut Rng, w: &mut World) -> Vec<u8> {
    w.first = [1, 1, 1, 7, 300, u32::MAX - 3][rng.below(6)];
    w.cancelled = rng.percent(5);
    let mut state_map = vec![];
    for (scope, key) in [(1, "a"), (1, "b"), (2, "a"), (3, "a"), (4, "é"), (4, "b")] {
        if rng.percent(35) {
            state_map.push(pb::start_message::StateEntry {
                scope: if rng.percent(1) {
                    rng.below(9) as i32
                } else {
                    scope
                },
                key: Bytes::from_static(key.as_bytes()),
                value: rng
                    .percent(75)
                    .then(|| pb_value(rng.pick(&["1", "", "0123456789"]))),
            });
        }
    }
    let mut some = |s: &str| rng.percent(25).then(|| s.to_string());
    let (scope, limit_key, idempotency_key) = (some("s"), some("l"), some("i"));
    let mut headers = vec![];
    if rng.percent(30) {
        headers.push(pb::Header {
            key: "x".into(),
            value: "y".into(),
        });
    }
    frame(pb::StartMessage {
        id: Bytes::from_static(b"1234"),
        debug_id: "inv_1".into(),
        key: if rng.percent(92) { "obj" } else { "" }.into(),
        headers,
        input: rng.percent(80).then(|| pb_value("in")),
        scope,
        limit_key,
        idempotency_key,
        attempt: 1 + rng.below(3) as u32,
        next_result_id: if rng.percent(1) { 0 } else { w.first },
        cancelled: w.cancelled,
        state_map,
        is_user_object_scope_partial_state: rng.percent(50),
        is_system_object_scope_partial_state: rng.percent(50),
        is_user_invocation_scope_partial_state: rng.percent(50),
        is_system_invocation_scope_partial_state: rng.percent(50),
        features: if rng.percent(30) { vec![3, 7] } else { vec![] },
    })
}

/// A result, of a variant the action allows, but for once in a while.
fn answer(rng: &mut Rng, result_id: u32, of: Owed) -> Vec<u8> {
    use pb::result_notification_message::Result as R;
    use MessageType::*;
    let v = R::Value(pb_value(rng.pick(&["v", "", "result"])));
    let failure = R::Failure(pb_failure(rng));
    let void = R::Void(pb::Void {});
    let keys = |keys: &[&'static str]| {
        R::StateKeys(pb::StateKeys {
            keys: keys
                .iter()
                .map(|k| Bytes::from_static(k.as_bytes()))
                .collect(),
        })
    };
    let n = rng.below(3);
    let result = match rng.below(60) {
        0 => None,
        1 => Some(failure),
        2 => Some(v),
        3 => Some(void),
        4 => Some(keys(&[])),
        _ => Some(match of {
            Owed::CallId => R::InvocationId("inv_callee".into()),
            Owed::Action(GetStateAction) if n > 0 => v,
            Owed::Action(GetStateKeysAction) => keys(&["a", "é"]),
            Owed::Action(CallAction | AttachInvocationAction) if n == 0 => failure,
            Owed::Action(CallAction | AttachInvocationAction) => v,
            Owed::Action(ReadSignalAction) if n == 0 => failure,
            Owed::Action(ReadSignalAction) if n == 1 => v,
            _ => void,
        }),
    };
    frame(pb::ResultNotificationMessage { result_id, result })
}

/// Reads what the VM wrote, as the runtime.
fn listen(w: &mut World, output: Bytes) {
    use MessageType::*;
    let mut decoder = Decoder::for_registry();
    decoder.push(output);
    while let Some(raw) = decoder.consume_next().unwrap() {
        let ty = raw.raw_header().ty();
        let payload = raw.into_payload();
        macro_rules! id {
            ($m:ident) => {
                pb::$m::decode(payload).unwrap().result_id
            };
        }
        let id = match ty {
            GetStateAction => id!(GetStateActionMessage),
            GetStateKeysAction => id!(GetStateKeysActionMessage),
            SetStateAction => id!(SetStateActionMessage),
            ClearStateAction => id!(ClearStateActionMessage),
            ClearAllStateAction => id!(ClearAllStateActionMessage),
            AttachInvocationAction => id!(AttachInvocationActionMessage),
            CancelInvocationAction => id!(CancelInvocationActionMessage),
            ReadSignalAction => id!(ReadSignalActionMessage),
            SendSignalAction => id!(SendSignalActionMessage),
            FlushAction => id!(FlushActionMessage),
            CallAction => {
                let m = pb::CallActionMessage::decode(payload).unwrap();
                w.owed.push((m.invocation_id_result_id, Owed::CallId));
                m.result_id
            }
            AtomicGroupAction => {
                use pb::atomic_group_action_message::action::Action as A;
                let m = pb::AtomicGroupActionMessage::decode(payload).unwrap();
                for action in m.actions {
                    let (id, ty) = match action.action.unwrap() {
                        A::SetState(a) => (a.result_id, ty),
                        A::ClearState(a) => (a.result_id, ty),
                        A::ClearAllState(a) => (a.result_id, ty),
                        A::CancelInvocation(a) => (a.result_id, ty),
                        A::SendSignal(a) => (a.result_id, ty),
                        A::Call(a) => {
                            w.owed.push((a.invocation_id_result_id, Owed::CallId));
                            (a.result_id, CallAction)
                        }
                    };
                    if id != 0 {
                        w.owed.push((id, Owed::Action(ty)));
                    }
                }
                m.result_id
            }
            _ => 0,
        };
        if id != 0 {
            w.owed.push((id, Owed::Action(ty)));
        }
    }
}

const ID: &str = "inv_1aGuEfH1fC0F1tDaHYyy2FfUD7DhkVvjSl";

fn random_id(rng: &mut Rng) -> &'static str {
    if rng.percent(85) {
        return ID;
    }
    rng.pick(&[
        "''",
        "inv_1",
        "prom_1aGuEfH1fC0F1tDaHYyy2FfUD7DhkVvjSl",
        "inv_2aGuEfH1fC0F1tDaHYyy2FfUD7DhkVvjSl",
        "inv_1aGuEfH1fC0-1tDaHYyy2FfUD7DhkVvjSl",
        "inv_1lYGhA16ahyf7N42dgm5tFLK9N8MT7fHC7",
        "inv_1lYGhA16ahyg0000000000000000000000",
        "inv_1000000000007N42dgm5tFLK9N8MT7fHC8",
        "inv_1ZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZZ",
    ])
}

fn random_scope(rng: &mut Rng) -> &'static str {
    if rng.percent(80) {
        return rng.pick(&["-", "-", "tenant-1", "a.b_c"]);
    }
    rng.pick(&["''", "a/b", "é", "ssssssssssssssssssssssssssssssssssssx"])
}

fn random_options(rng: &mut Rng, w: &World) -> String {
    let parent = if rng.percent(1) {
        "42".to_string()
    } else if w.spans > 0 && rng.percent(40) {
        (1 + rng.below(w.spans as usize)).to_string()
    } else {
        "-".into()
    };
    let name = rng.pick(&["-", "-", "step", "é"]);
    format!("{name}:{parent}:{}", rng.pick(&["0", "0", "1", "2", "3"]))
}

fn random_value(rng: &mut Rng) -> &'static str {
    rng.pick(&["s:-", "s:616263", "f:500:boom", "f:42:née:k:v"])
}

/// The next bytes of the runtime, sometimes only a part of them.
fn deliver(rng: &mut Rng, w: &mut World, mut bytes: Vec<u8>) -> String {
    if bytes.len() > 1 && rng.percent(2) {
        let i = rng.below(bytes.len());
        match rng.below(3) {
            0 => bytes[i] ^= 1 << rng.below(8),
            1 => bytes[i] = rng.below(256) as u8,
            _ => {
                bytes.remove(i);
            }
        }
    }
    w.rest.extend(bytes);
    let mut n = w.rest.len();
    if rng.percent(10) {
        n = 1 + rng.below(n);
    }
    let chunk: Vec<u8> = w.rest.drain(..n).collect();
    format!("in {}", hex(&chunk))
}

fn next_line(rng: &mut Rng, w: &mut World, state: AttemptState) -> String {
    if state == AttemptState::Starting {
        return match rng.below(60) {
            0 => "close".into(),
            1 => "flush -:-:0".into(),
            2 => "take".into(),
            3 => "shutdown".into(),
            4 => "end s:-".into(),
            5 => "cancel inv_1 -:-:0 0".into(),
            6 => "err 500 early trace - Retry -".into(),
            7 if w.rest.is_empty() => {
                let result = answer(rng, 1, Owed::CallId);
                deliver(rng, w, result)
            }
            8..=12 => "ready".into(),
            _ if !w.rest.is_empty() => deliver(rng, w, vec![]),
            _ => {
                let start = start(rng, w);
                deliver(rng, w, start)
            }
        };
    }
    let o = random_options(rng, w);
    let want = rng.below(2);
    // Misuse ends the attempt: most scripts go on for a while.
    let stray = rng.percent(1);
    if w.grouped && !stray {
        // What a group can hold, and what goes around it.
        return match rng.below(16) {
            0..=3 => random_write(rng, &o, want),
            4 | 5 => random_call(rng, &o),
            6 => format!("cancel {} {o} {want}", random_id(rng)),
            7 => random_signal(rng, &o, want),
            8 => random_span(rng, w),
            9 => "beat".into(),
            10 => "gabort".into(),
            11 | 12 => random_runtime(rng, w),
            13 => "take".into(),
            _ => format!("gend {o} {want}"),
        };
    }
    let s = rng.pick(&["uo", "so", "ui", "si"]);
    match rng.below(64) {
        0..=3 => format!("get {s} {} {o}", rng.pick(&["a", "b", "c", "é", "''"])),
        4 | 5 => format!("keys {s} {o}"),
        6..=12 => random_write(rng, &o, want),
        13..=16 => random_call(rng, &o),
        17 | 18 => {
            let (id, scope) = (random_id(rng), random_scope(rng));
            let target = match rng.below(3) {
                0 => format!("i:{id}"),
                1 => format!("w:Wf:k:{scope}"),
                _ => {
                    let key = rng.pick(&["-", "k"]);
                    let idempotency_key = rng.pick(&["idem", "idem", "idem", "''"]);
                    format!("p:Svc:{key}:h:{idempotency_key}:{scope}")
                }
            };
            format!("attach {target} {o}")
        }
        19 => format!("cancel {} {o} {want}", random_id(rng)),
        20 | 21 => format!("sigread {} {} {o}", rng.pick(&["go", "''"]), rng.below(3)),
        22 => random_signal(rng, &o, want),
        23..=25 => format!("flush {o}"),
        26..=30 => "gstart".into(),
        31..=33 => random_span(rng, w),
        34 => "beat".into(),
        35 => format!("commit {s} {}", rng.pick(&["0", "14", "23", "1000"])),
        36 => "input".into(),
        37 => rng.pick(&["ready", "feature 3", "feature 4"]).into(),
        38 => match rng.below(5) {
            0 => format!("end {}", random_value(rng)),
            1 => "shutdown".into(),
            2 => "close".into(),
            3 => rng
                .pick(&[
                    "err 500 boom trace - Retry -",
                    "err 0 b '' 1500 Retry k:v",
                    "err 65535 é tr 1500 Pause -",
                    "missing",
                ])
                .into(),
            _ => "beat".into(),
        },
        39 if stray => rng.pick(&["gend -:-:0 1", "gabort", "endcommit"]).into(),
        39..=50 => "take".into(),
        _ => random_runtime(rng, w),
    }
}

fn random_write(rng: &mut Rng, o: &str, want: usize) -> String {
    let s = rng.pick(&["uo", "so", "ui", "si"]);
    let key = rng.pick(&["a", "b", "c", "é", "''"]);
    match rng.below(7) {
        0..=3 => {
            let value = rng.pick(&["-", "31", "30313233343536373839"]);
            format!("set {s} {key} {value} {o} {want}")
        }
        4 | 5 => format!("clear {s} {key} {o} {want}"),
        _ => format!("clearall {s} {o} {want}"),
    }
}

fn random_call(rng: &mut Rng, o: &str) -> String {
    let scope = random_scope(rng);
    let limit = if scope == "-" && rng.percent(95) {
        "-"
    } else {
        rng.pick(&["-", "-", "-", "limit", "''"])
    };
    let at = if rng.percent(1) {
        "max"
    } else {
        rng.pick(&["-", "0", "1234"])
    };
    format!(
        "{} Svc h {} {} {scope} {limit} {} {} {at} {o}",
        rng.pick(&["call", "send"]),
        rng.pick(&["-", "k", "''"]),
        rng.pick(&["-", "-", "-", "idem", "''"]),
        rng.pick(&["-", "hd=v"]),
        rng.pick(&["-", "6162"]),
    )
}

fn random_signal(rng: &mut Rng, o: &str, want: usize) -> String {
    let value = if rng.percent(30) {
        "-"
    } else {
        random_value(rng)
    };
    let name = rng.pick(&["go", "''"]);
    format!("sigsend {} {name} {value} {o} {want}", random_id(rng))
}

fn random_span(rng: &mut Rng, w: &World) -> String {
    let some = 1 + rng.below(w.spans.max(1) as usize);
    if w.spans > 0 && rng.percent(35) {
        let value = if rng.percent(50) {
            "-"
        } else {
            random_value(rng)
        };
        return format!("spanend {some} {value}");
    }
    let parent = if w.spans > 0 && rng.percent(50) {
        some.to_string()
    } else {
        "-".into()
    };
    format!("span {} {parent}", rng.pick(&["turn", "''"]))
}

/// What the runtime says next: what it owes, in any order, and rarely what it must not say.
fn random_runtime(rng: &mut Rng, w: &mut World) -> String {
    if !w.rest.is_empty() {
        return deliver(rng, w, vec![]);
    }
    let flush = Owed::Action(MessageType::FlushAction);
    let mut bytes = vec![];
    if rng.percent(3) {
        bytes = match rng.below(9) {
            0 => frame(pb::StartMessage {
                next_result_id: 1,
                ..Default::default()
            }),
            1 => frame(pb::HeartbeatMessage {}),
            2 => frame(pb::SignalNotificationMessage {
                signal_id: rng.below(4) as i32,
            }),
            3 => answer(rng, 0, flush),
            4 => answer(rng, w.first.saturating_sub(1), flush),
            5 => answer(rng, w.first.saturating_add(50), flush),
            // Another protocol's type, reserved bits, a type nobody has.
            6 => vec![4, 0, 0, 0, 0, 0, 0, 0],
            7 => vec![0x80, 1, 0x80, 0, 0, 0, 0, 0],
            _ => vec![0xfc, 0, 0, 0, 0, 0, 0, 0],
        };
    } else if !w.cancelled && rng.percent(6) {
        w.cancelled = true;
        bytes = frame(pb::SignalNotificationMessage {
            signal_id: pb::BuiltInSignal::Cancel as i32,
        });
    } else {
        for _ in 0..1 + rng.below(2) {
            if !w.owed.is_empty() {
                let i = rng.below(w.owed.len());
                let (id, of) = w.owed.remove(i);
                bytes.extend(answer(rng, id, of));
            }
        }
    }
    if bytes.is_empty() {
        return "take".into();
    }
    deliver(rng, w, bytes)
}

fn script(rng: &mut Rng) -> String {
    let keep = [4096, 4096, 4, 0][rng.below(4)];
    let content_type = ProtocolVersion::maximum_supported_version().content_type();
    let mut vm_options = Options::default();
    vm_options.keep_written_values_up_to = keep;
    let headers = vec![("content-type".to_string(), content_type.to_string())];
    let mut vm = CoreExplicitRecoveryVM::new(headers, vm_options).unwrap();
    let mut log = format!("new {keep}\n");
    let mut w = World::default();
    // Some calls when it is over: nothing may come of them.
    let mut late = 4;
    for _ in 0..6 + rng.below(40) {
        let line = next_line(rng, &mut w, vm.state());
        let answer = match call(&mut vm, &line) {
            Ok(answer) => {
                match line.split(' ').next().unwrap() {
                    "gstart" | "commit" => w.grouped = true,
                    "gend" | "gabort" | "endcommit" => w.grouped = false,
                    "span" => w.spans += 1,
                    _ => {}
                }
                answer
            }
            Err(e) => {
                let invalid = if e.is_invalid_input() { "i" } else { "" };
                format!("E{}{invalid} {}", e.code(), e.message())
            }
        };
        // It is one line, whatever is in it, such as the name of a key.
        let answer = answer.replace('\n', "\\n").replace('\r', "\\r");
        let output = vm.take_output();
        let (state, cancelled, close) = (vm.state(), vm.is_cancelled(), vm.should_close_output());
        writeln!(log, "{line}\n= {answer}\n@ {state:?} {cancelled} {close}").unwrap();
        writeln!(log, "> {}", hex(&output)).unwrap();
        listen(&mut w, output);
        if state == AttemptState::Closed {
            late -= 1;
            if late == 0 {
                break;
            }
        }
    }
    log
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let seed: u64 = args[1].parse().unwrap();
    let mut rng = Rng(seed.wrapping_mul(0x9E3779B97F4A7C15) | 1);
    for _ in 0..args[2].parse::<usize>().unwrap() {
        println!("{}", script(&mut rng));
    }
}
