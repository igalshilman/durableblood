#!/usr/bin/env python3
"""What `make try` tells of what `blood test` says."""
import contextlib, io, os, stat, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "template"))
sys.dont_write_bytecode = True
from service import lint, test, told, unreached

SAID = """query-v2 test scope=reaching
invoice.it works (depth 0, Direct) native
  pass cases=1
durable ran: Invoice.pay, charge
()

invoice.a thing that never is (depth 0, Direct) native
  fail cases=1: blood failure: assert failed in durable:durable.Stories.fail (sdk/laws.blood:214)
in none of 5 stories: it flies

  rerun: blood test 'invoice.a thing that never is' --engine native
invoice.it is paid (depth 0, Direct) native
  fail cases=1: durable ran: Invoice.pay, charge
not always: it is paid
  handler: charge(5)
  => fails: no
blood failure: assert failed in durable:durable.Stories.fail (sdk/laws.blood:214)
not always: it is paid

durable ran: Invoice.pay, charge
not always: it is paid
  handler: charge(5)
  => fails: no

  rerun: blood test 'invoice.it is paid' --engine native
invoice.one is two (depth 0, Direct) native
  fail cases=1: blood failure: assert failed in invoice:invoice.one is two (examples/invoice/invoice_tests.blood:80)
1 != 2

  rerun: blood test 'invoice.one is two' --engine native
invoice.it takes for ever (depth 0, Direct) native
  timeout cases=1: case timed out after 60000 ms
  rerun: blood test 'invoice.it takes for ever' --engine native --timeout='invoice.it takes for ever=120'
listed=0 picked=5 executed=5 passed=1 failed=4 skipped=0 refused=0
"""

WANTED = [
    '\ntest "a thing that never is"\nin none of 5 stories: it flies',
    '\ntest "it is paid"\nnot always: it is paid\n  handler: charge(5)\n  => fails: no',
    '\ntest "one is two"\nblood failure: assert failed in invoice:invoice.one is two (examples/invoice/invoice_tests.blood:80)\n1 != 2',
    '\ntest "it takes for ever"\ncase timed out after 60000 ms. Make the input smaller, set other bounds of `Start` to 0, or see "Long workflows" in AGENTS.md',
    "listed=0 picked=5 executed=5 passed=1 failed=4 skipped=0 refused=0",
]

if told(SAID) != WANTED: sys.exit("template/service.py tells " + "\n".join(told(SAID)))

# What the tests of another service get to doesn't count here.
SHOP = """query-v2 test scope=reaching
shop.a book is sold (depth 0, Direct) native
  pass cases=1
durable ran: Shop.checkout, Stock.reserve, charge, ask
transfer.money moves (depth 0, Direct) native
  pass cases=1
durable ran: Stock.add, refund
"""

UNREACHED = [
    "examples/shop: no test gets to refund",
    "examples/shop: no test gets to Stock.add",
    "examples/shop: no test gets to Shop.recall",
    "examples/shop: no test gets to Stock.left",
]

if sorted(unreached("examples/shop", SHOP)) != sorted(UNREACHED): sys.exit("template/service.py tells " + "\n".join(unreached("examples/shop", SHOP)))

# A request that a story asks for is still one that no test may have looked at.
with tempfile.TemporaryDirectory() as home:
    def write(name, text):
        with open(os.path.join(home, name), "w") as file: file.write(text)
    write("package.blood", 'Package { name: "mail", deps: [Dep { name: "durable" }] }')
    write("main.blood", "@derive(durable.Act)\npub fn tell(id: str, once: str) -> durable.Request<durable.Nothing> { durable.post(\"http://mail\", id, once) }\n")
    said = "mail.it is told (depth 0, Direct) native\n  pass cases=1\ndurable ran: tell\n"
    os.chdir(home)
    write("workspace.blood", 'Workspace { members: ["."] }')
    write("main_tests.blood", 'test "it is told" { }\n')
    if unreached(".", said) != ["no test looks at what tell asks the server: `tell(..).asks`"]: sys.exit(f"template/service.py tells {unreached('.', said)} of a request")
    write("main_tests.blood", 'test "it is told" { assert tell("1", "k").asks.url == "http://mail" }\n')
    if unreached(".", said): sys.exit(f"template/service.py tells {unreached('.', said)} of a request that a test looks at")
    # A test that fails is what matters, and not that all of them got somewhere.
    with open("blood", "w") as file: file.write("#!/bin/sh\necho 'listed=0 picked=1 failed='$FAILS\nexit $FAILS\n")
    os.chmod("blood", stat.S_IRWXU)
    path = os.environ["PATH"]
    for fails, wanted in (("1", ["not yet"]), ("0", ["no test gets to tell"])):
        os.environ.update(PATH=home + os.pathsep + path, FAILS=fails)
        with contextlib.redirect_stdout(io.StringIO()): got = test(["."])
        if got != wanted: sys.exit(f"template/service.py tells {got} when {fails} fail")
    os.environ["PATH"] = path

    # What the compiler can't see.
    if lint(["."]) != ["no bundle has tell.Acts, so nobody does it"]: sys.exit(f"template/service.py finds {lint(['.'])}")
    declared = 'pub const {}: durable.State<u64> = durable.State {{ service: "{}", name: "count" }}\n'
    write("main.blood", declared.format("ONE", "Stock") + declared.format("OTHER", "Shelf") + "pub bundle Actions = { tell.Acts }\n@derive(durable.Act)\npub fn tell(id: str, once: str) -> str {}\n")
    if lint(["."]): sys.exit(f"template/service.py finds {lint(['.'])} where nothing is")
    write("main.blood", declared.format("ONE", "Stock") + declared.format("OTHER", "Stock"))
    if lint(["."]) != ["ONE and OTHER go by the same name, 'count'"]: sys.exit(f"template/service.py finds {lint(['.'])}")
    os.chdir("/")
