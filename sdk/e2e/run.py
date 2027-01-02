#!/usr/bin/env python3
"""Runs the template and the examples behind a real restate-server, and checks what comes out.

Usage: run.py DIRECTORY RESTATE_SERVER VERSION: where the executables of the examples are, the server, and
the version of the protocol it speaks, or `actors` for the example with those. That takes a server that knows them. What they write stays in a temporary directory.
"""
import base64, collections, concurrent.futures, http.server, json, os, random, re, resource, shutil, signal, socket, struct, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request

examples, server_binary = map(os.path.abspath, sys.argv[1:3])
version = sys.argv[3]
KEYS = "RESTATE_IDENTITY_KEYS"
work = tempfile.mkdtemp(prefix="examples-e2e-")
direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
running = []

# Below those that Linux and macOS give to outgoing connections, which could take one before it is listened to.
ports = iter(random.sample(range(20_000, 32_000), 1_000))

def free_port():
    for port in ports:
        with socket.socket() as s:
            try: s.bind(("127.0.0.1", port))
            except OSError: continue
            return port

INGRESS, ADMIN, NODE = (free_port() for _ in range(3))
PORTS = collections.defaultdict(free_port)

def start(name, *command, **env):
    log = open(os.path.join(work, name + ".log"), "ab")
    running.append(subprocess.Popen(command, stdout=log, stderr=log, cwd=work, env={**os.environ, **env}, start_new_session=True))
    return running[-1]

def start_example(name, key=None, port=None, **more):
    """All of them take requests of the server alone, but for the template, which nobody gave a key."""
    guarded = {} if name == "app" else {KEYS: key or id_in_log("server", r"(publickeyv1_\w+)")}
    return start(name, os.path.join(examples, name), PORT=str(port or PORTS[name]), BANK=f"http://127.0.0.1:{PORTS['bank']}", API=f"http://127.0.0.1:{PORTS['bank']}", **guarded, **more)

CROWD = 400
# For all of them, here and in the programs that are started. A Mac gives 256.
few, many = resource.getrlimit(resource.RLIMIT_NOFILE)
resource.setrlimit(resource.RLIMIT_NOFILE, (4_096 if many == resource.RLIM_INFINITY else min(many, max(few, 4_096)), many))

class Bank(http.server.BaseHTTPRequestHandler):
    """Does what it is asked once for each key. It is down when somebody asks for the first time, the answer to
    whoever has order `lost` gets lost once it is done, and an order for something slow takes a second, as does its refund.
    The refunds for `crowd` have an answer when all of them are there: more than there can be threads."""
    asked, done, known, pages, lock = collections.Counter(), {}, set(), [], threading.Lock()
    crowd = threading.Barrier(CROWD, timeout=20)

    def do_POST(self):
        key, what = self.headers["idempotency-key"], json.loads(self.rfile.read(int(self.headers["content-length"])))
        with self.lock:
            self.asked[key] += 1
            if self.path == "/login": return self.answer(503, "down") if self.asked[key] == 1 else self.answer(200, "let me in")
            if self.headers["authorization"] == "Bearer let me in": self.known.add(what["id"])
            if self.path == "/charges" and what.get("item") == "nothing": return self.answer(402, "no money")
            if self.asked[key] == 1 and what != "3": return self.answer(503, "down")
            is_lost = key not in self.done and self.path == "/charges" and what["id"] == "lost"
            self.done.setdefault(key, (self.path, what))
        if is_lost: return self.close_connection
        if what.get("item") == "slow" if self.path == "/charges" else what.startswith("slow"): time.sleep(1)
        if self.path == "/refunds" and what.startswith("crowd"):
            try: self.crowd.wait()
            except threading.BrokenBarrierError: pass
        self.answer(200, f"payment-{what['id']}" if self.path == "/charges" else None)

    def do_GET(self):
        """An API with pages, that notes when it is asked."""
        with self.lock: self.pages.append(time.time())
        self.answer(200, f"this is {self.path}")

    def answer(self, status, says):
        body = json.dumps(says).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_): pass

def charged(id): return [what["cents"] for path, what in Bank.done.values() if path == "/charges" and what["id"] == id]
def refunded(id): return [what for path, what in Bank.done.values() if path == "/refunds" and what == id]

def log_of(name): return open(os.path.join(work, name + ".log")).read()

def request(port, path, body=None, method="POST", timeout=30):
    data = None if body is None else body if isinstance(body, bytes) else json.dumps(body).encode()
    asked = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data, {"content-type": "application/json", "accept": "application/json"}, method=method)
    try:
        with direct.open(asked, timeout=timeout) as response: status, text = response.status, response.read()
    except urllib.error.HTTPError as error: status, text = error.code, error.read()
    try: return status, json.loads(text) if text else None
    except ValueError: return status, text.decode()

def dies(process):
    """The one that is started is killed, and the one that serves goes with it."""
    serve = watched(process)
    process.kill()
    process.wait()
    def is_there(pid):
        try: os.kill(pid, 0); return True
        except ProcessLookupError: return False
    eventually("nobody is left", lambda: serve and not any(map(is_there, serve)), 5)

def eventually(what, check, seconds=20):
    until = time.time() + seconds
    while True:
        try: found = check()
        except OSError: found = None
        if found: return found
        if time.time() > until: raise AssertionError(f"never: {what}")
        time.sleep(0.1)

def expect(what, got, wanted):
    if got != wanted: raise AssertionError(f"{what}: {got}, not {wanted}")
    print(f"ok  {what}", flush=True)

def call(path, body=None): return request(INGRESS, "/" + path, body)

def send(path, body):
    status, sent = call(path + "/send", body)
    assert status == 202, sent
    return sent["invocationId"]

def outcome(invocation): return request(INGRESS, f"/restate/invocation/{invocation}/attach", method="GET")
def kill(invocation): return request(ADMIN, f"/invocations/{invocation}/kill", method="PATCH")
def resolve(awakeable, value): return request(INGRESS, f"/restate/awakeables/{awakeable}/resolve", value)
def cancel(invocation): return request(ADMIN, f"/invocations/{invocation}/cancel", method="PATCH")

def waits(invocation):
    """Until it waits for something from outside."""
    query = {"query": f"select status from sys_invocation where id = '{invocation}'"}
    eventually(f"{invocation} suspends", lambda: "suspended" in str(request(ADMIN, "/query", query)))
    return invocation

def id_in_log(name, pattern): return eventually(f"{pattern} in the log of {name}", lambda: re.search(pattern, log_of(name)))[1]

def at_once(*calls):
    with concurrent.futures.ThreadPoolExecutor(len(calls)) as pool: return list(pool.map(lambda c: call(*c), calls))

def shop(process):
    def order(id, item="book", cents=1500): return {"id": id, "item": item, "cents": cents}
    expect("an object keeps its state", call("Stock/book/add", 3), (200, 3))
    expect("an order goes through", call("Shop/checkout", order("1")), (200, "payment-1"))
    expect("and takes one from the stock", call("Stock/book/left"), (200, 2))
    expect("sold out", call("Shop/checkout", order("2", "pen"))[0], 410)
    expect("what isn't an order is refused", call("Shop/checkout", b'{"id":')[0], 400)

    call("Stock/nothing/add", 1)
    expect("a charge is refused", call("Shop/checkout", order("3", "nothing"))[0], 402)
    eventually("what was reserved is given back", lambda: call("Stock/nothing/left") == (200, 1))
    expect("and the money, once", refunded("3"), ["3"])
    call("Stock/lost/add", 1)
    expect("the answer of the bank gets lost", call("Shop/checkout", order("lost", "lost")), (200, "payment-lost"))
    expect("and it is paid once", (charged("lost"), refunded("lost")), ([1500], []))
    expect("by who has the token of the bank", "lost" in Bank.known, True)

    call("Stock/slow/add", 42)
    began = time.time()
    results = at_once(*(("Shop/checkout", order(f"s{n}", "slow")) for n in range(40)))
    expect("forty are slow, and don't wait for each other", ([status for status, _ in results], time.time() - began < 15), ([200] * 40, True))
    invocation = send("Shop/checkout", order("s40", "slow"))
    eventually("the bank has the money", lambda: charged("s40"))
    process.send_signal(signal.SIGTERM)
    expect("the shop is stopped, and ends well", process.wait(15), 0)
    process = start_example("shop")
    expect("the order goes through", outcome(invocation), (200, "payment-s40"))
    # Once when the bank was down, and once more.
    expect("the bank wasn't asked again: the shop had finished that first", [count for key, count in Bank.asked.items() if Bank.done.get(key, ("", {}))[1] == order("s40", "slow")], [2])

    invocation = send("Shop/checkout", order("s41", "slow"))
    eventually("the bank has the money", lambda: charged("s41"))
    dies(process)
    process = start_example("shop")
    expect("the shop crashes, and the order goes through", outcome(invocation), (200, "payment-s41"))
    expect("and it is paid once", charged("s41"), [1500])

    ids = [f"slow{n}" for n in range(10)]
    began = time.time()
    expect("one handler makes ten slow refunds, all at the same time", (call("Shop/recall", ids)[0], time.time() - began < 5), (200, True))
    expect("each of them once", [refunded(id) for id in ids], [[id] for id in ids])
    ids = [f"crowd{n}" for n in range(CROWD)]
    expect("four hundred wait for each other", (call("Shop/recall", ids)[0], Bank.crowd.broken, [len(refunded(id)) for id in ids]), (200, False, [1] * CROWD))

    invocation = waits(send("Shop/checkout", order("4", cents=200_000)))
    approval = id_in_log("shop", r"approve 4\? (\S+)")
    dies(process)
    resolve(approval, True)
    time.sleep(0.5)
    start_example("shop")
    expect("the shop dies, and the order goes on where it was", outcome(invocation), (200, "payment-4"))
    expect("nothing is done twice", (log_of("shop").count("approve 4?"), charged("4")), (1, [200_000]))

    invocation = waits(send("Shop/checkout", order("5", cents=200_000)))
    resolve(id_in_log("shop", r"approve 5\? (\S+)"), False)
    expect("not approved", outcome(invocation)[0], 403)

    invocation = waits(send("Shop/checkout", order("6", cents=200_000)))
    cancel(invocation)
    expect("cancelled", outcome(invocation)[0], 409)
    expect("and never charged", charged("6"), [])

    results = at_once(*(("Shop/checkout", order(str(n))) for n in range(10, 15)))
    expect("five want the last one", sorted(status for status, _ in results), [200, 410, 410, 410, 410])

def watched(process):
    """The one that serves, for the one that is started."""
    return [int(pid) for pid in subprocess.run(["pgrep", "-P", str(process.pid)], capture_output=True, text=True).stdout.split()]

def transfer(process):
    def run(source, to, cents): return "Transfer/run", {"from": source, "to": to, "cents": cents}
    for account in ("ann", "bob"):
        call(f"Account/{account}/open")
        expect(f"{account} has 100", call(f"Account/{account}/deposit", 100), (200, 100))
    expect("a transfer goes through", call(*run("ann", "bob", 30))[0], 200)
    expect("not enough money", call(*run("ann", "bob", 71))[0], 402)
    expect("fraud", call(*run("ann", "mallory", 1))[0], 403)
    expect("nobody is there", call(*run("ann", "nobody", 1))[0], 404)
    at_once(*(run(*(("ann", "bob") if n % 2 else ("bob", "ann")), 10 + n) for n in range(10)))
    eventually("as much money as before", lambda: sum(call(f"Account/{who}/balance")[1] for who in ("ann", "bob")) == 200)
    expect("as much money as before", True, True)
    [serves] = watched(process)
    os.kill(serves, signal.SIGKILL)
    expect("the one that serves is killed, and there is another", call(*run("ann", "bob", 1))[0], 200)
    expect("started by the same", (len(watched(process)), watched(process) != [serves], log_of("transfer").count("and starts again")), (1, True, 1))
    # One that doesn't react any more. The other waits as long as its actions may take, and no longer.
    [stuck] = watched(process)
    os.kill(stuck, signal.SIGSTOP)
    process.terminate()
    eventually("one that is stuck is ended", lambda: process.poll() is not None, 15)
    expect("with the one that started it", subprocess.run(["ps", "-o", "stat=", "-p", str(stuck)], capture_output=True, text=True).stdout.strip()[:1] in ("", "Z"), True)
    start_example("transfer")

def signup(_):
    invocation = waits(send("Signup/run", "ann@example.com"))
    resolve(id_in_log("signup", r"Is this you\? (\S+),"), None)
    expect("who clicks is welcome", outcome(invocation), (200, True))
    expect("with one mail each", (log_of("signup").count("Is this"), log_of("signup").count("Welcome")), (1, 1))

def food(process):
    def order(id): return send(f"Order/{id}/run", {"dish": "soup", "address": "Elm St 1", "cents": 1500})
    ordered = order("f1")
    id_in_log("food", r"(Answer order f1)")
    dies(process)
    start_example("food")
    expect("the kitchen says yes after a crash", eventually("it is up", lambda: [call("Order/f1/answer", True)])[0][0], 200)
    expect("so it is too late to call it off", call("Order/f1/call_off")[0], 409)
    call("Order/f1/cooked")
    id_in_log("food", r"(bring order f1 to Elm St 1)")
    call("Order/f1/arrived")
    expect("the dinner is there, and paid", (outcome(ordered), call("Order/f1/stage"), charged("f1"), refunded("f1")), ((200, "Delivered"), (200, "Delivered"), [1500], []))
    expect("an order is taken once", call("Order/f1/run", {"dish": "soup", "address": "Elm St 1", "cents": 1500})[0], 409)
    ordered = order("f2")
    id_in_log("food", r"(Answer order f2)")
    call("Order/f2/call_off")
    expect("who calls it off has the money back", (outcome(ordered), refunded("f2"), call("Order/f2/answer", True)[0]), ((200, "PaidBack"), ["f2"], 409))

def digest(_):
    at_once(*[("Digest/ann/add", str(n)) for n in range(10)])
    id_in_log("digest", r"(to ann: .*)")
    sent = re.findall(r"to ann: (.*), once", log_of("digest"))
    expect("ten pieces of news are in one mail", [sorted(mail.split(", ")) for mail in sent], [[str(n) for n in range(10)]])

def limiter(_):
    pages = at_once(*[("Reader/read", n) for n in range(4)])
    expect("everybody has a page", pages, [(200, f"this is /pages/{n}") for n in range(4)])
    came = sorted(Bank.pages)
    # Restate's clock and that of the service are the same here.
    expect("two at once, and then one a second", (came[2] - came[0] > 0.8, came[3] - came[0] > 1.8), (True, True))

def lock(_):
    names = [f"job{n}" for n in range(6)]
    results = at_once(*(("Job/run", name) for name in names))
    expect("everybody gets the lock", [status for status, _ in results], [200] * 6)
    lines = [line for line in log_of("lock").splitlines() if line.startswith("job")]
    expect("one at a time", [lines[n + 1] for n in range(0, 12, 2)], [lines[n].replace("begins", "is finished") for n in range(0, 12, 2)])

    expect("who gives no id is refused, and blocks nobody", call("Lock/printer/acquire", "somebody")[0], 400)
    # Somebody has it whom the test invents: an id of an invocation that never was.
    somebody = "sign_1" + base64.urlsafe_b64encode(bytes(range(28))).decode().rstrip("=")
    expect("somebody takes it", call("Lock/printer/acquire", somebody)[0], 200)
    waiting = [waits(send("Job/run", name)) for name in ("one", "two")]
    cancel(waiting[0])
    expect("one gives up", outcome(waiting[0])[0], 409)
    call("Lock/printer/release", somebody)
    expect("and the next has it", outcome(waiting[1])[0], 200)

def agent(_):
    expect("the model answers", call("Chat/a/say", "hello"), (200, "You said: hello"))
    first = waits(send("Chat/b/say", "delete it"))
    query = {"query": f"select id from sys_invocation where target = 'Chat/b/say' and id != '{first}'"}
    with concurrent.futures.ThreadPoolExecutor(1) as pool:
        second = pool.submit(call, "Chat/b/say", "hello")
        cancel(eventually("the second is in the line", lambda: request(ADMIN, "/query", query)[1]["rows"])[0]["id"])
        status, said = second.result()
        # The SDK goes by these words: `is_cancellation` in journal.blood.
        expect("whoever waits for its turn and is cancelled never runs", (status, said["message"][:6].lower()), (409, "cancel"))
    cancel(first)
    expect("and the one before it goes on until it is cancelled itself", outcome(first)[0], 409)

def escrow(_):
    def order(id, buyer="ann", seller="bob", ship_ms=60_000, inspect_ms=60_000): return {"id": id, "buyer": buyer, "seller": seller, "cents": 1500, "ship_ms": ship_ms, "inspect_ms": inspect_ms}
    def ended(status, payout=None): return 200, {"status": status, "payout": payout}
    def moved(id): return [line.split()[0] for line in log_of("escrow").splitlines() if re.match(rf"(capture|pay out|refund) .*(for |-){id}\b", line)]
    def shipped(id): resolve(id_in_log("escrow", rf"ship {id}, and say so with (\S+)"), None)
    def says(id, verdict): resolve(id_in_log("escrow", rf"{id} is on its way.* with (\S+)"), verdict)
    expect("declined", call("Escrow/run", order("e1", buyer="broke")), ended("declined"))
    expect("nobody ships", call("Escrow/run", order("e2", ship_ms=300)), ended("refunded: not shipped"))
    invocation = send("Escrow/run", order("e3", inspect_ms=300))
    shipped("e3")
    expect("no word from the buyer", outcome(invocation), ended("paid out", "payout-e3"))
    invocation = send("Escrow/run", order("e4"))
    shipped("e4")
    says("e4", "Dispute")
    resolve(id_in_log("escrow", r"e4 is disputed.* with (\S+)"), "Refund")
    expect("the arbiter refunds", outcome(invocation), ended("refunded: dispute"))
    invocation = send("Escrow/run", order("e5", seller="closed"))
    shipped("e5")
    says("e5", "Accept")
    expect("the seller has no account", outcome(invocation), ended("refunded: payout failed"))
    invocation = send("Escrow/run", order("e6"))
    id_in_log("escrow", "(ship e6)")
    cancel(waits(invocation))
    expect("cancelled", outcome(invocation)[0], 409)
    expect("money moves once", [moved(f"e{n}") for n in range(1, 7)], [["capture"], ["capture", "refund"], ["capture", "pay"], ["capture", "refund"], ["capture", "pay", "refund"], ["capture", "refund"]])

def app(_):
    expect("template: an invoice is paid", call("Invoice/pay", {"id": "a1", "cents": 1500}), (200, "payment-a1"))

def tutorial(_):
    expect("hello", call("Greeter/greet", "Ann"), (200, "Hello, Ann!"))
    expect("a hotel that is refused", call("Travel/book", {"id": "t1", "city": "Atlantis"})[0], 404)
    expect("and nobody has the flight", [name in log_of("tutorial") for name in ("a flight to Atlantis", "no flight for t1")], [True, True])
    call("Points/ann/add", 5)
    expect("points", (call("Points/ann/spend", 3), call("Points/ann/spend", 3), call("Points/ann/balance")), ((200, True), (200, False), (200, 2)))
    expect("two seats", [call("Cinema/visit", guest)[0] for guest in ("ann", "bob", "cy")], [200, 200, 410])
    expect("all pages", call("Sales/report"), (200, 300))
    invocation = send("Holiday/ask", {"who": "ann", "days": 3})
    resolve(id_in_log("tutorial", r"wants 3 days off (\S+)"), False)
    expect("the boss says no", outcome(invocation), (200, False))
    call("Bikes/rome/give_back")
    invocation = waits(send("Ride/run", "rome"))
    cancel(invocation)
    expect("a ride is cancelled", outcome(invocation)[0], 409)
    expect("and the bike is back", call("Bikes/rome/take"), (200, True))
    expect("the company that answers first", call("Taxi/order"), (200, {"company": "near", "cents": 400}))
    expect("a table", (call("Table/window/hold", "ann"), call("Table/window/hold", "bob")), ((200, True), (200, False)))
    call("Table/window/leave")
    expect("and it is free again", call("Table/window/hold", "bob"), (200, True))
    expect("but nobody can say that the time is over", call("Table/window/is_over", {"guest": "bob", "until": 0})[0] in (400, 403, 404), True)
    expect("the kitchen says that it is ready", call("Waiter/order", "soup"), (200, "a hot soup"))
    expect("a loan that nobody applied for", call("Loan/a1/stage"), (200, None))
    call("Loan/a2/decide", True)
    expect("a workflow is told before it runs", call("Loan/a2/run", 700), (200, "PaidOut"))
    invocation = waits(send("Loan/a1/run", 900))
    expect("it waits, and says so", call("Loan/a1/stage"), (200, "Waits"))
    expect("and is told", (call("Loan/a1/decide", True)[0], outcome(invocation), call("Loan/a1/stage")), (200, (200, "PaidOut"), (200, "PaidOut")))
    status, said = call("Loan/a1/decide", False)
    # The model says the same: `COMPLETED` in story.blood.
    expect("a promise is completed once", (status, said["message"]), (409, "promise was already completed"))
    expect("and a workflow runs once", (call("Loan/a1/run", 900)[0], len(re.findall("900 cents", log_of("tutorial")))), (409, 1))
    expect("a payment", call("Checkout/pay", {"id": "c1", "item": "book", "cents": 900}), (200, "payment-c1"))

def wallet(process):
    def order(id, item="book", cents=30): return {"id": id, "who": "ann", "item": item, "cents": cents}
    def money(): return call("Wallet/ann/money")[1]
    expect("an actor commits", call("Wallet/ann/fill", {"id": "salary", "cents": 200_00}), (200, 200_00))
    expect("once, whoever asks again", call("Wallet/ann/fill", {"id": "salary", "cents": 200_00}), (200, 200_00))
    expect("a view reads it", money(), 200_00)
    expect("an actor calls another, acts, and sends", call("Shop/1/buy", order("1")), (200, "Sent"))
    eventually("the letter is written", lambda: "writes ann: book is on its way as parcel-1" in log_of("wallet"))
    expect("and asked again it knows", call("Shop/1/buy", order("1")), (200, "Sent"))
    expect("the money is gone once", money(), 199_70)
    expect("it is too heavy", call("Shop/2/buy", order("2", "piano")), (200, "Refused"))
    eventually("the money comes back", lambda: money() == 199_70)
    expect("a view reads ids", call("Wallet/ann/payments"), (200, ["1", "2"]))
    call("Wallet/bob/fill", {"id": "salary", "cents": 30})
    expect("an actor asks several at the same time", call("Family/smith/share", ["ann", "bob"]), (200, 200_00))
    expect("and does several things", sorted(re.findall(r"(\w+): together you have 20000 cents", log_of("wallet"))), ["ann", "bob"])

    expect("an actor's action may take longer than Restate waits", call("Shop/3/buy", order("3", "anvil", 10)), (200, "Sent"))
    expect("and happens once", log_of("wallet").count("ships anvil"), 1)

    expect("an actor's action that never works is given up", call("Shop/9/buy", order("9", "vase", 10)), (200, "Refused"))
    expect("after three times", log_of("wallet").count("drops vase"), 3)
    eventually("and that money comes back", lambda: money() == 199_70 - 10)

    expect("who hears nothing in time goes on without", call("Family/smith/may_buy", order("8", "castle", 5)), (200, False))

    def asked(id): return id_in_log("wallet", rf"May ann buy {id}\? (\S+)")
    bought = send("Shop/4/buy", order("4", "bike", 100_00))
    resolve(asked("bike"), True)
    expect("it waits for one with a journal", outcome(bought), (200, "Sent"))
    refused = send("Shop/5/buy", order("5", "boat", 100_00))
    resolve(asked("boat"), False)
    expect("which says no", outcome(refused), (200, "Refused"))

    crashed = send("Shop/6/buy", order("6", "ring", 99_00 + 1_00))
    permit = asked("ring")
    call("Wallet/ann/fill", {"id": "gift", "cents": 100_00})
    dies(process)
    process = start_example("wallet")
    resolve(permit, True)
    expect("it crashes, and runs again", outcome(crashed), (200, "Sent"))
    expect("and asked once", log_of("wallet").count("May ann buy ring?"), 1)
    expect("and paid once", money(), 199_70 - 10 - 100_00 + 100_00 - 100_00)

    stopped = send("Shop/7/buy", order("7", "yacht", 100_00))
    asked("yacht")
    expect("it can be cancelled", cancel(stopped)[0], 202)
    expect("and hears so from who it waits for", outcome(stopped)[0], 409)
    expect("before it pays", "7" in call("Wallet/ann/payments")[1], False)

    before = money()
    many = [(f"Shop/m{n}/buy", order(f"m{n}", "pen", 1)) for n in range(40)]
    expect("many at once", {answer for answer in at_once(*many)}, {(200, "Sent")})
    expect("each pays once", money(), before - 40)

    call("Wallet/rich/fill", {"id": "first", "cents": 1})
    crashing = send("Wallet/rich/fill", {"id": "second", "cents": 2**64 - 1})
    eventually("more money than fits in a number crashes the service, again and again", lambda: log_of("wallet").count("and starts again") >= 3)
    expect("and the others go on", {answer for answer in at_once(*((f"Shop/c{n}/buy", order(f"c{n}", "pen", 1)) for n in range(5)))}, {(200, "Sent")})
    kill(crashing)
    expect("whoever started it sees nothing of it", (process.poll(), money()), (None, before - 45))
    history(process)

def history(process, clients=8, calls=40, wallets=4):
    """Many use the same few wallets, and ask again and again by the same few ids, while the service is killed. Some hang up early, and never know
    what came of it. Who called what when, and what it said, goes to `history.jsonl`: `wallet/history_tests.blood` looks for an order that explains it."""
    done, lock, is_over = [], threading.Lock(), threading.Event()
    def client(n):
        r = random.Random()
        for _ in range(calls):
            wallet, what, id = r.randrange(wallets), r.choice(["fill", "pay", "pay", "give_back", "money"]), r.randrange(12)
            cents = 10 + id if what == "fill" else 7 + 5 * id
            body = {"fill": {"id": str(id), "cents": cents}, "pay": {"id": str(id), "cents": cents}, "give_back": str(id), "money": None}[what]
            hangs_up = what != "money" and r.randrange(8) == 0
            began = time.monotonic_ns()
            try: status, said = request(INGRESS, f"/Wallet/shared-{wallet}/{what}", body, timeout=r.uniform(0.001, 0.03) if hangs_up else 30)
            except OSError: status, said = None, None
            ended = time.monotonic_ns()
            assert status == 200 or hangs_up and status is None, (status, said)
            with lock: done.append({"client": n, "wallet": wallet, "began": began, "ended": ended if status else None, "what": what, "id": id, "cents": cents,
                                    "money": said if what in ("fill", "money") else None, "is_paid": said if what == "pay" else None})
            # Whoever has hung up is somebody else from then on, as that call may still go on.
            if status is None: n += clients
    def killer():
        nonlocal process
        while not is_over.wait(0.002):
            if len(done) < 50 * (len(killed) + 1): continue
            dies(process)
            process = start_example("wallet")
            killed.append(process)
    killed = []
    kills = threading.Thread(target=killer)
    kills.start()
    with concurrent.futures.ThreadPoolExecutor(clients) as pool: [one.result() for one in [pool.submit(client, n) for n in range(clients)]]
    is_over.set()
    kills.join()
    with open(os.path.join(examples, "history.jsonl"), "w") as file: file.writelines(json.dumps(one) + "\n" for one in sorted(done, key=lambda one: one["began"]))
    unknown = sum(one["ended"] is None for one in done)
    print(f"    {len(done)} calls, {len(killed)} kills, {unknown} that hung up")
    expect("many use the same wallets while it is killed, and hang up", (len(done), len(killed) > 3, unknown > 0), (clients * calls, True, True))

def warehouse(process):
    def book(id, qty, sku="pen", at="north"): return call(f"Warehouse/{at}/book", {"id": id, "sku": sku, "qty": qty})
    def report(at="north"): return call(f"Warehouse/{at}/report")
    expect("a view of tables that nobody wrote", report(), (200, []))
    expect("an actor writes into its tables", (book("1", 5), book("2", -1)), ((200, 5), (200, 4)))
    expect("once, whoever asks again", book("2", -1), (200, 4))
    expect("and not what can't be", book("3", -9)[0], 409)
    expect("SQL counts", report(), (200, [{"sku": "pen", "qty": 4, "moves": 2}]))
    expect("a message goes with what is written", (book("4", -2), bool(eventually("more is bought", lambda: "buys 10 of pen" in log_of("warehouse")))), ((200, 2), True))
    dies(process)
    process = start_example("warehouse")
    expect("the tables are there afterwards", (book("4", -2), report()), ((200, 2), (200, [{"sku": "pen", "qty": 2, "moves": 3}])))

    # Who reads while others write sees all of a commit: each books one.
    booked = at_once(*[(f"Warehouse/busy/{what}", {"id": str(n), "sku": "pen", "qty": 1} if what == "book" else None) for n in range(40) for what in ("book", "report")])
    expect("many write and read", ({status for status, _ in booked}, sorted(said for _, said in booked if isinstance(said, int))), ({200}, list(range(1, 41))))
    expect("and a view never sees half of it", {lines[0]["qty"] - lines[0]["moves"] for _, lines in booked if isinstance(lines, list) and lines}, {0})

    # Each is there four times, with the indexes.
    names = [f"{n:02}" + "x" * 30_000 for n in range(20)]
    began = time.time()
    expect("large tables are written", [book(name[:2], 7, name, "large")[1] for name in names], [7] * 20)
    wrote = time.time()
    expect("and read", [(line["sku"], line["qty"]) for line in report("large")[1]], [(name, 7) for name in names])
    read = time.time()
    # These may be too large to come with the request. Then a view reads one page after the other.
    booked = at_once(*[(f"Warehouse/large/{what}", {"id": f"again {n}", "sku": names[n], "qty": 7} if what == "book" else None) for n in range(8) for what in ("book", "report")])
    expect("and read while others write", ({status for status, _ in booked}, {line["qty"] - 7 * line["moves"] for _, lines in booked if isinstance(lines, list) for line in lines}), ({200}, {0}))
    print(f"    2 MB: {(wrote - began) / 20 * 1000:.0f} ms for each of 20 commits, {(read - wrote) * 1000:.0f} ms to read them, {time.time() - read:.1f} s for 8 more of both at once", flush=True)

    # More commits than it takes until the pages are written anew, twice. Amid them it is killed, and has to read them all again.
    with concurrent.futures.ThreadPoolExecutor(50) as pool:
        booking = [pool.submit(book, str(n), 1, f"item {n % 7}", "long") for n in range(300)]
        eventually("many are booked", lambda: sum(one.done() for one in booking) > 150, 60)
        dies(process)
        process = start_example("warehouse")
        expect("none is lost, and none is there twice", {one.result()[0] for one in booking}, {200})
    expect("whoever is killed in the middle", [(line["sku"], line["qty"], line["moves"]) for line in report("long")[1]], [(f"item {n}", 43 if n < 6 else 42, 43 if n < 6 else 42) for n in range(7)])

    # With hardly any memory it reads all of that from the file, which has no name.
    dies(process)
    process = start_example("warehouse", RESTATE_SQL_CACHE_MEMORY="4KiB")
    large = report("large")
    booked = at_once(*[(f"Warehouse/large/{what}", {"id": f"third {n}", "sku": names[n], "qty": 7} if what == "book" else None) for n in range(8) for what in ("book", "report")])
    expect("with hardly any memory all is the same", ({status for status, _ in booked}, report("large")[1] == [dict(line, qty=line["qty"] + 7 * (n < 8), moves=line["moves"] + (n < 8)) for n, line in enumerate(large[1])]), ({200}, True))
    if os.path.isdir("/proc/self/fd"): expect("and the file is used", max(map(nameless, watched(process))) > 10_000, True)

def nameless(pid):
    """How large the largest file is that it has open, and that nobody else can."""
    files = [f"/proc/{pid}/fd/{fd}" for fd in os.listdir(f"/proc/{pid}/fd")]
    return max([os.stat(file).st_size for file in files if "restate-cache-" in os.readlink(file)], default=0)

def never_reads(port):
    """Asks for the manifest again and again, and takes nothing of what it is sent."""
    def frame(kind, flags, stream, body): return struct.pack(">I", len(body))[1:] + struct.pack(">BBI", kind, flags, stream) + body
    path = b"\x04" + bytes([len("/discover")]) + b"/discover"
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
    s.settimeout(3)
    s.connect(("127.0.0.1", port))
    # As much as there is may come, for all it says.
    s.sendall(b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n" + frame(4, 0, 0, struct.pack(">HI", 4, 2**31 - 1)) + frame(8, 0, 0, struct.pack(">I", 2**31 - 1 - 65535)))
    # GET and http are in the table of HPACK.
    try: s.sendall(b"".join(frame(1, 5, 1 + 2 * n, b"\x82\x86" + path + b"\x01\x01x") for n in range(40_000)))
    except OSError: pass
    return s

def guarded(name):
    """The rest of the checks shows that the server may ask."""
    def told(port, path="/discover", method="GET"):
        said = subprocess.run(["curl", "--silent", "--noproxy", "*", "--http2-prior-knowledge", "--max-time", "10", "--request", method, "--write-out", "\n%{http_code}", f"http://127.0.0.1:{port}{path}"], capture_output=True, text=True).stdout
        body, status = said.rsplit("\n", 1)
        return int(status), body
    eventually(f"{name} is up", lambda: told(PORTS[name], "/health")[0] == 200)
    expect("a request that isn't signed is refused", (told(PORTS[name]), told(PORTS[name], "/invoke/Transfer/run", "POST")), ((401, "the request isn't signed"),) * 2)
    expect("the template takes any, without a key", told(PORTS["app"])[0], 200)
    deaf = never_reads(PORTS["app"])
    began = time.time()
    expect("one that doesn't take its answers holds up nobody", (told(PORTS["app"], "/health")[0], time.time() - began < 1), (200, True))
    deaf.close()
    # The key of another server.
    other = start_example(name, "publickeyv1_ChjENKeMvCtRnqG2mrBK1HmPKufgFUc98K8B3ononQvp", PORTS["other"])
    eventually("another is up", lambda: told(PORTS["other"], "/health")[0] == 200)
    status, said = request(ADMIN, "/deployments", {"uri": f"http://127.0.0.1:{PORTS['other']}"})
    expect("a server with another key is refused", (status >= 400, "401" in str(said)), (True, True))
    other.kill()
    broken = start_example(name, "publickeyv1_no", PORTS["broken"])
    expect("what isn't a key stops the service", broken.wait(10) != 0, True)

def main():
    # Its key is made here, as `openssl genpkey -algorithm ed25519` makes one. The server says what the public half is.
    with open(os.path.join(work, "private.pem"), "w") as pem:
        pem.write("-----BEGIN PRIVATE KEY-----\n" + base64.b64encode(bytes.fromhex("302e020100300506032b657004220420") + os.urandom(32)).decode() + "\n-----END PRIVATE KEY-----\n")
    http.server.ThreadingHTTPServer.request_queue_size = 1_000
    bank = http.server.ThreadingHTTPServer(("127.0.0.1", PORTS["bank"]), Bank)
    threading.Thread(target=bank.serve_forever, daemon=True).start()
    start("server", server_binary, "--node-name", "one", RESTATE_BASE_DIR=os.path.join(work, "data"),
          RESTATE_BIND_ADDRESS=f"127.0.0.1:{NODE}", RESTATE_INGRESS__BIND_ADDRESS=f"127.0.0.1:{INGRESS}", RESTATE_ADMIN__BIND_ADDRESS=f"127.0.0.1:{ADMIN}",
          RESTATE_REQUEST_IDENTITY_PRIVATE_KEY_PEM_FILE=os.path.join(work, "private.pem"),
          # How long an attempt may wait before it is to suspend. A second is what the slow actions take.
          RESTATE_WORKER__INVOKER__INACTIVITY_TIMEOUT="1s", RESTATE_DEFAULT_INACTIVITY_TIMEOUT="1s",
          # 1.8 speaks V7 at most without it.
          RESTATE_EXPERIMENTAL_ENABLE_PROTOCOL_V8=str(version != "7").lower())
    checks = [wallet, warehouse] if version == "actors" else [app, tutorial, shop, transfer, signup, food, digest, limiter, lock, agent, escrow]
    processes = [start_example(check.__name__) for check in checks]
    for name in [check.__name__ for check in checks]:
        eventually(f"the server takes {name}", lambda: request(ADMIN, "/deployments", {"uri": f"http://127.0.0.1:{PORTS[name]}"})[0] == 201, 60)
    eventually("the server is ready", lambda: call("Wallet/nobody/money" if version == "actors" else "Stock/book/left")[0] == 200)
    for check, process in zip(checks, processes): check(process)
    if version == "actors": return
    guarded("transfer")
    spoken = {"query": "select distinct pinned_service_protocol_version as version from sys_invocation where pinned_service_protocol_version is not null"}
    expect(f"all of it with V{version}", request(ADMIN, "/query", spoken)[1]["rows"], [{"version": int(version)}])

failed = False
try: main()
except BaseException as error:
    failed = True
    print(f"BAD {error}\nsee the logs in {work}")
    sys.exit(1)
finally:
    # With whatever they started: `restate-server` from npm is a script that starts the real one.
    for process in running:
        try: os.killpg(process.pid, signal.SIGKILL)
        # It has ended by itself. A Mac calls that not permitted.
        except (ProcessLookupError, PermissionError): pass
        process.wait()
    # The logs stay if something went wrong. What the server stored is large.
    shutil.rmtree(work if not failed else os.path.join(work, "data"), ignore_errors=True)
