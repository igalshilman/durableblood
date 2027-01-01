#!/usr/bin/env python3
"""What the real SQLite does with random tables, statements and queries, for `sql/reference_tests.blood`.

    sql/reference.py SEED SCRIPTS > sql/reference.corpus
    sql/reference.py check FILE      whether the real SQLite can read what those tests left there

Each line is a script: a schema, and then commits and queries with what came of them. The same seed gives the same scripts.
SQLite is the one in `apsw`, as its versions write some numbers differently. `make reference` installs it."""

import base64, json, math, pathlib, random, sys, tempfile

import apsw

WORDS = ["", "a", "A", "ab", "aB", "abc", " b ", "b%c", "b_c", "10", "9", "-3", "1.5", "0x10", "1e3", "é", "ÉA", "naïve", "日本", "o'k", "it\nis", "a" * 300]
WHOLES = [0, 1, 2, 3, 5, 7, 10, -1, -3, 255, 256, 65536, 2**31, -(2**31), 2**53, 2**53 + 1, 2**63 - 1, -(2**63)]
REALS = [0.0, 0.5, -0.5, 1.5, 2.5, -2.5, 3.0, 0.1, 1e-7, 1e15, 1e20, 123456.789, 1 / 3]
COLUMNS = ["a", "b", "c", "d"]
AFFINITIES = ["INTEGER", "TEXT", "REAL", "NUMERIC", ""]


class Script:
    def __init__(self, r):
        self.r = r
        self.tables = []

    def pick(self, *of): return self.r.choice(of)
    def some(self, one_in): return self.r.randrange(one_in) == 0

    def value(self):
        kind = self.r.randrange(10)
        if kind == 0: return None
        if kind < 5: return self.r.choice(WHOLES[:9]) if self.r.randrange(4) else self.r.choice(WHOLES)
        if kind < 7: return self.r.choice(REALS)
        return self.r.choice(WORDS)

    def literal(self):
        one = self.value()
        if one is None: return "NULL"
        if isinstance(one, str): return "'" + one.replace("'", "''") + "'"
        if one == -(2**63): return "(-9223372036854775807 - 1)"
        return repr(one) if one >= 0 else f"({one!r})"

    def leaf(self, names):
        if not names or self.some(3): return self.literal()
        return self.r.choice(names)

    def expression(self, names, depth=2):
        if depth == 0 or self.some(4): return self.leaf(names)
        e = lambda: self.expression(names, depth - 1)
        kind = self.r.randrange(21)
        if kind < 3: return f"({e()} {self.pick('+', '-', '*', '/', '%')} {e()})"
        if kind < 4: return f"({e()} {self.pick('&', '|', '<<', '>>')} {e()})"
        if kind < 5: return f"({e()} || {e()})"
        if kind < 8: return f"({self.condition(names, depth - 1)})"
        if kind == 8: return f"CASE WHEN {self.condition(names, depth - 1)} THEN {e()} ELSE {e()} END"
        if kind == 9: return f"CASE {e()} WHEN {e()} THEN {e()} WHEN {e()} THEN {e()} END"
        if kind == 10: return f"CAST({e()} AS {self.pick('INTEGER', 'TEXT', 'REAL', 'NUMERIC')})"
        if kind == 11: return f"{self.pick('coalesce', 'ifnull', 'nullif')}({e()}, {e()})"
        if kind == 12: return f"{self.pick('length', 'upper', 'lower', 'abs', 'typeof', 'hex', 'quote', 'sign', 'unicode')}({e()})"
        if kind == 13: return f"substr({e()}, {self.r.randrange(-4, 5)}{self.pick('', f', {self.r.randrange(-3, 4)}')})"
        if kind == 14: return f"{self.pick('min', 'max')}({e()}, {e()}, {e()})"
        if kind == 15: return f"{self.pick('instr', 'trim', 'ltrim', 'rtrim')}({e()}, {e()})"
        if kind == 16: return f"replace({e()}, {e()}, {e()})"
        if kind == 17: return f"round({e()}{self.pick('', ', 1', ', 2')})"
        if kind == 18: return f"{self.pick('-', '+', '~', 'NOT ')}{self.leaf(names)}"
        if kind == 19: return f"iif({self.condition(names, depth - 1)}, {e()}, {e()})"
        return f"{self.pick('date', 'datetime', 'time', 'julianday', 'unixepoch')}({self.pick('0', '86400', '951782400', '1700000000')}, 'unixepoch'{self.pick('', ', ' + chr(39) + '+1 month' + chr(39), ', ' + chr(39) + 'start of month' + chr(39), ', ' + chr(39) + '-3 days' + chr(39))})"

    def condition(self, names, depth=1):
        e = lambda: self.expression(names, max(depth - 1, 0))
        kind = self.r.randrange(12)
        if kind < 5: return f"{e()} {self.pick('=', '<>', '<', '<=', '>', '>=')} {e()}"
        if kind == 5: return f"{e()} IS {self.pick('', 'NOT ')}{self.pick('NULL', e())}"
        if kind == 6: return f"{e()} {self.pick('', 'NOT ')}BETWEEN {e()} AND {e()}"
        if kind == 7: return f"{e()} {self.pick('', 'NOT ')}IN ({e()}, {e()}, {e()})"
        if kind == 8: return f"{e()} {self.pick('', 'NOT ')}LIKE {self.pick(chr(39) + 'a%' + chr(39), chr(39) + '%b_c' + chr(39), chr(39) + '_' + chr(39), e())}"
        if kind == 9: return f"{e()} GLOB {self.pick(chr(39) + 'a*' + chr(39), chr(39) + '[a-c]?' + chr(39), chr(39) + '*[^0-9]' + chr(39))}"
        if depth > 0: return f"({self.condition(names, depth - 1)}) {self.pick('AND', 'OR')} ({self.condition(names, depth - 1)})"
        return f"{e()} = {e()}"

    # --- The schema

    def schema(self):
        made = []
        for t in ["t", "u", "v"][: self.r.randrange(1, 4)]:
            columns = COLUMNS[: self.r.randrange(2, 5)]
            parts = []
            for c in columns:
                one = f"{c} {self.r.choice(AFFINITIES)}"
                if self.some(6): one += " COLLATE NOCASE"
                if self.some(8): one += " NOT NULL"
                if self.some(6): one += f" DEFAULT {self.literal()}"
                if self.some(9): one += " UNIQUE"
                if self.some(12): one += f" CHECK ({self.condition([c], 0)})"
                parts.append(one.strip())
            key, tail = "id INTEGER PRIMARY KEY", ""
            if self.some(5): key, tail = self.pick("id INT PRIMARY KEY NOT NULL", "id TEXT PRIMARY KEY NOT NULL"), self.pick(" WITHOUT ROWID", "")
            elif self.some(6): key += " AUTOINCREMENT"
            if self.tables and self.some(2):
                parts.append(f"up INTEGER REFERENCES {self.tables[0][0]}(id) ON DELETE {self.pick('CASCADE', 'SET NULL', 'RESTRICT')}")
                columns = columns + ["up"]
            made.append(f"CREATE TABLE {t} ({key}, {', '.join(parts)}){tail}")
            self.tables.append((t, ["id"] + columns))
        for i in range(self.r.randrange(0, 4)):
            t, columns = self.r.choice(self.tables)
            on = ", ".join(self.r.sample(columns, self.r.randrange(1, 3)))
            if self.some(4): on += self.pick(" DESC", " COLLATE NOCASE")
            if self.some(25): on = f"{self.pick('lower', 'length', 'abs')}({self.pick('a', 'b')})"
            made.append(f"CREATE {self.pick('', '', '', 'UNIQUE ')}INDEX i{i} ON {t} ({on})" + (f" WHERE {self.condition(['a'], 0)}" if self.some(5) else ""))
        if self.some(4):
            t, columns = self.tables[0]
            made.append(f"CREATE VIEW seen AS SELECT id, a, b FROM {t} WHERE {self.condition(['a', 'b'])}")
        if self.some(4):
            made.append("CREATE TABLE log (n INTEGER PRIMARY KEY, what TEXT)")
            t = self.tables[0][0]
            event, row = self.pick(("INSERT", "new"), ("DELETE", "old"), ("UPDATE", "old"))
            made.append(f"CREATE TRIGGER told {self.pick('AFTER', 'BEFORE')} {event} ON {t} BEGIN INSERT INTO log (what) VALUES ('{event} ' || quote({row}.a)); END")
        return made

    # --- What is changed

    def change(self):
        t, columns = self.r.choice(self.tables)
        kind = self.r.randrange(10)
        where = f" WHERE {self.condition(columns)}"
        if kind < 6:
            given = [c for c in columns if c != "id" or self.some(3)]
            values = [self.value() for _ in given]
            for i, c in enumerate(given):
                if c in ("id", "up"): values[i] = self.r.randrange(1, 12)
            text = f"INSERT {self.pick('', '', '', 'OR IGNORE ', 'OR REPLACE ')}INTO {t} ({', '.join(given)}) VALUES ({', '.join('?' for _ in given)})"
            if "OR" not in text and self.some(4): text += " ON CONFLICT " + self.pick("DO NOTHING", f"(id) DO UPDATE SET a = excluded.a, b = {self.expression(['a', 'excluded.b'], 1)}".replace("(a ", f"({t}.a ").replace(" a)", f" {t}.a)"))
            return text, values
        if kind == 6:
            s, others = self.r.choice(self.tables)
            return f"INSERT OR IGNORE INTO {t} (a, b) SELECT {self.expression(others, 1)}, {self.expression(others, 1)} FROM {s} ORDER BY id LIMIT 20", []
        if kind < 9:
            c = self.r.choice([c for c in columns if c != "id"])
            return f"UPDATE {t} SET {c} = {self.expression(columns)}{where}", []
        return f"DELETE FROM {t}{where}", []

    # --- What is asked. Always in an order that leaves nothing open.

    def query(self):
        t, columns = self.r.choice(self.tables)
        s, others = self.r.choice(self.tables)
        kind = self.r.randrange(13)
        e, one = self.expression, [f"x.{c}" for c in columns]
        both = one + [f"y.{c}" for c in others]
        if kind < 2: return f"SELECT x.*, {e(one)} AS e FROM {t} x WHERE {self.condition(one)} ORDER BY x.id{self.pick('', ' DESC')}{self.pick('', ' LIMIT 3', ' LIMIT 4 OFFSET 2')}"
        if kind == 2: return f"SELECT {e(one)} AS e, {e(one)} AS f, x.id FROM {t} x ORDER BY {e(one, 1)} {self.pick('', 'DESC', 'NULLS LAST', 'COLLATE NOCASE')}, x.id"
        # SQLite 3.55 loses the rows of x that have no y when this is asked of an integer key. With the + it doesn't look for a range of keys.
        on = self.condition(both).replace("y.id LIKE 'a%'", "+y.id LIKE 'a%'")
        if kind == 3: return f"SELECT x.id AS i, y.id AS j, {e(both)} AS e FROM {t} x {self.pick('JOIN', 'LEFT JOIN')} {s} y ON {self.pick('x.id = y.id', 'x.a = y.a', 'x.b = y.a', on)} ORDER BY i, j"
        if kind == 4: return f"SELECT {self.pick('typeof(x.a)', 'x.b', e(one, 1))} AS g, count(*) AS n, count(x.a) AS m, {self.pick('sum(', 'total(', 'avg(', 'min(', 'max(', 'count(DISTINCT ', 'sum(DISTINCT ')}{e(one, 1)}) AS s FROM {t} x GROUP BY g{self.pick('', ' HAVING count(*) > 1')} ORDER BY g, n, m, s"
        if kind == 5: return f"SELECT x.id, x.a FROM {t} x WHERE {self.pick('EXISTS', 'NOT EXISTS')} (SELECT 1 FROM {s} y WHERE {self.pick('y.a = x.a', 'y.id = x.b', 'y.b = x.a AND y.id > 2', self.pick('y.id > x.id', self.condition(both)))}) ORDER BY x.id"
        if kind == 6: return f"SELECT x.id FROM {t} x WHERE x.a {self.pick('IN', 'NOT IN')} (SELECT y.{self.r.choice(others)} FROM {s} y) ORDER BY x.id"
        if kind == 7: return f"SELECT DISTINCT {e(one, 1)} AS e FROM {t} x {self.pick('UNION', 'UNION ALL', 'EXCEPT', 'INTERSECT')} SELECT y.a FROM {s} y ORDER BY 1"
        if kind == 8: return f"SELECT x.id, {self.pick('row_number()', 'rank()', 'count(*)', 'sum(x.a)', 'lag(x.a)', 'max(x.b)')} OVER ({self.pick('', 'PARTITION BY x.b ')}ORDER BY x.a, x.id) AS w FROM {t} x ORDER BY x.id"
        if kind == 9: return f"SELECT x.id, (SELECT {self.pick('count(*)', 'max(y.a)', 'min(y.id)')} FROM {s} y WHERE {self.pick('y.a = x.a', 'y.b = x.b', 'y.id = x.id')}) AS n FROM {t} x ORDER BY x.id"
        if kind == 10: return f"SELECT x.id AS i, y.id AS j, z.id AS k, {e(both, 1)} AS e FROM {t} x JOIN {s} y ON {self.pick('x.a = y.a', 'x.id = y.b', 'x.id <= y.id')} LEFT JOIN {t} z ON {self.pick('z.b = y.b', 'z.id = y.id')} ORDER BY i, j, k LIMIT 30"
        if kind == 11: return f"SELECT count(*) AS n, {self.pick('min', 'max', 'sum', 'avg')}({e(one, 1)}) AS s, group_concat(x.a, '/') AS g FROM (SELECT * FROM {t} ORDER BY id) x WHERE {self.condition(one)}"
        return f"WITH some AS (SELECT x.id AS i, {e(one)} AS e FROM {t} x) SELECT i, e, (SELECT count(*) FROM some) AS n FROM some WHERE {self.condition(['i', 'e'])} ORDER BY i"


def can_be_told(rows):
    """JSON has no infinity. Text that isn't any is not asked for, and a blob comes as base64."""
    for row in rows:
        for one in row:
            if isinstance(one, bytes) or isinstance(one, float) and not math.isfinite(one): return False
            if isinstance(one, str) and "\0" in one: return False
    return True


def run(seed):
    script = Script(random.Random(seed))
    db = apsw.Connection(":memory:")
    db.execute("PRAGMA foreign_keys = ON")
    schema = []
    for one in script.schema():
        try: db.execute(one); schema.append(one)
        except apsw.Error: pass
    steps = []

    def ask(text, values=[], **more):
        try: asked = db.execute(text, values); rows = [list(row) for row in asked.fetchall()]
        except (apsw.Error, OverflowError) as why: steps.append({"query": text, "values": values, "why": str(why)}); return
        if can_be_told(rows): steps.append({"query": text, "values": values, "rows": rows, "is_loose": any(word in text for word in ("GROUP BY", "DISTINCT", "UNION", "EXCEPT", "INTERSECT", "min(", "max(")), **more})

    for _ in range(script.r.randrange(3, 9)):
        commit = [script.change() for _ in range(script.r.randrange(1, 6))]
        why = None
        db.execute("BEGIN")
        try:
            for text, values in commit: db.execute(text, values)
            db.execute("COMMIT")
        except apsw.Error as wrong:
            why = str(wrong)
            if db.in_transaction: db.execute("ROLLBACK")
        steps.append({"commit": [{"text": text, "values": values} for text, values in commit], "why": why})
        for _ in range(3): ask(script.query())
    for t, _ in script.tables: ask(f"SELECT * FROM {t} ORDER BY id", is_all=True)
    return {"seed": seed, "schema": schema, "steps": steps}


def check(images):
    """Each is a database without a fault, with the rows that the last queries of its script tell of."""
    scripts = {script["seed"]: script for script in map(json.loads, open("sql/reference.corpus"))}
    wrong, images = [], list(map(json.loads, open(images)))
    if len(images) < len(scripts) * 0.8: wrong.append(f"only {len(images)} files for {len(scripts)} scripts")
    for image in images:
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory, "db")
            path.write_bytes(base64.b64decode(image["bytes"]))
            db = apsw.Connection(str(path))
            try:
                for pragma in ("integrity_check", "foreign_key_check"):
                    found = db.execute(f"PRAGMA {pragma}").fetchall()
                    if found not in ([("ok",)], []): wrong.append(f"{image['seed']}: {found}")
                for step in scripts[image["seed"]]["steps"]:
                    if step.get("is_all") and [list(row) for row in db.execute(step["query"])] != step["rows"]: wrong.append(f"{image['seed']}: {step['query']}")
            except apsw.Error as why: wrong.append(f"{image['seed']}: {why}")
            db.close()
    return wrong


if __name__ == "__main__":
    if sys.argv[1] == "check": sys.exit("\n".join(check(sys.argv[2])) or None)
    seed, scripts = int(sys.argv[1]), int(sys.argv[2])
    for i in range(scripts): print(json.dumps(run(seed * 1_000_000 + i), ensure_ascii=False, separators=(",", ":")))
