"""One rule decides who gets credit for a sale, on every screen."""
from datetime import date
from decimal import Decimal

from app.intelligence.finance.margins import build_margin_report
from app.intelligence.net_sales import detailed_sales
from app.intelligence.rep_credit import RepCredit, load_rep_credit
from app.intelligence.sales_ops.facts import account_index, build_sales_lines, scope_to_rep
from app.intelligence.sales_ops.scorecards import rep_scorecards
from app.intelligence.sales_report import build_sales_facts

START, END = date(2026, 12, 1), date(2026, 12, 31)
NAMES = {"u1": "Elena Ruiz", "u2": "Miguel"}
ASSIGNED = {"c1": "u2", "c2": "u2", "c3": ""}
CREDIT = RepCredit(ASSIGNED, NAMES)


def inv(number, customer, amount, rep=""):
    return {"qb_id": number, "date": date(2026, 12, 5), "customer_id": customer, "customer_name": customer,
            "status": "open", "sales_rep": rep, "total": amount, "tax": "0", "currency": "USD",
            "line_items": [{"item_id": "w", "amount": amount, "quantity": "1", "name": "Wine"}]}


SALES = [inv("1", "c1", "100.00", "elena  ruiz"),   # her name, though Miguel has the customer now
         inv("2", "c2", "40.00"),                   # names nobody: Miguel has the customer
         inv("3", "c3", "7.00", "Old Rep"),         # not on the team
         inv("4", "c3", "3.00")]                    # nobody at all


def _lines():
    accounts = account_index([{"qb_customer_id": c, "assigned_rep_id": r} for c, r in ASSIGNED.items()])
    return build_sales_lines(invoices=detailed_sales(SALES), accounts=accounts, items={}, unit_costs={},
                             rep_names=NAMES)[0]


def test_the_invoice_comes_first_then_the_customers_rep_then_nobody():
    assert CREDIT.of("c1", "ELENA RUIZ") == ("user:u1", "Elena Ruiz")
    assert CREDIT.of("c1", "") == ("user:u2", "Miguel")
    assert CREDIT.of("c1", "Old Rep") == ("name:Old Rep", "Old Rep")
    assert CREDIT.of("c3", None) == ("", "")


def test_two_people_with_one_name_are_never_guessed():
    twins = RepCredit({"c1": "a"}, {"a": "Ana Diaz", "b": "ana diaz"})
    assert twins.of("c1", "Ana Diaz") == ("name:Ana Diaz", "Ana Diaz")
    assert twins.of("c1", "") == ("user:a", "Ana Diaz (#a)")  # never one line for two people


def test_sales_desk_sales_report_and_margins_give_each_rep_the_same_total():
    want = {"Elena Ruiz": Decimal("100"), "Miguel": Decimal("40"), "Old Rep": Decimal("7"), "": Decimal("3")}
    cards = rep_scorecards(_lines(), START, END)["scorecards"]
    assert {c["rep_label"].replace("Unassigned", ""): Decimal(c["revenue"]) for c in cards} == want

    report = build_sales_facts(current_invoices=SALES, prior_invoices=[], current=(START, END),
                               prior=(date(2025, 12, 1), date(2025, 12, 31)), items={}, brand_overrides={}, credit=CREDIT)
    totals = {}
    for fact in report["facts"]:
        rep = report["reps"][fact[4]]
        totals[rep] = totals.get(rep, Decimal(0)) + Decimal(fact[5]) / 100
    assert totals == want

    margins = build_margin_report(
        SALES, [], items={"w": {"name": "Wine"}}, dimension="rep", start=START, end=END, currency="USD",
        customers={c: {"name": c, "territory": None, "rep": None} for c in ASSIGNED}, credit=CREDIT,
        source_system="t", source_observed_at="t")
    got = {r["label"]: Decimal(r["net_revenue"]) for r in margins["rows"]}
    assert got["Miguel"] == 40 and got["Elena Ruiz"] == 100


def test_credit_is_not_access():
    """Elena's name is on c1's invoice, but c1 is Miguel's customer: only he may see it."""
    assert scope_to_rep(_lines(), "u1", NAMES) == []
    mine = scope_to_rep(_lines(), "u2", NAMES)
    assert {line.account_id for line in mine} == {"c1", "c2"}
    assert {(line.rep_key, line.rep_label) for line in mine} == {("user:u2", "Miguel")}


def test_the_stamp_changes_when_a_customer_moves():
    assert RepCredit({"c1": "u1"}, NAMES).stamp() != CREDIT.stamp()


def test_it_reads_only_this_company():
    asked = []

    class Query:
        def __init__(self, table): self.table = table
        def select(self, *_): return self
        def order(self, _): return self
        def range(self, a, b): self.span = (a, b + 1); return self
        def eq(self, *where): asked.append((self.table, *where)); return self
        def execute(self):
            rows = {"accounts": [{"qb_customer_id": "c1", "assigned_rep_id": "u1"}, {"qb_customer_id": None}],
                    "users": [{"id": "u1", "full_name": None, "email": "e@x.co"}]}
            return type("R", (), {"data": rows[self.table][slice(*self.span)]})()

    credit = load_rep_credit(type("DB", (), {"table": lambda self, t: Query(t)})(), "co")
    assert credit.of("c1", "") == ("user:u1", "e@x.co")
    assert asked == [("accounts", "company_id", "co"), ("users", "company_id", "co")]


def test_a_credit_follows_the_seller_however_the_name_was_typed():
    sales = [inv("1", "c1", "100.00", "elena ruiz"), inv("2", "c1", "50.00", "Elena Ruiz")]
    back = {"qb_id": "9", "txn_date": "2026-12-06", "date": date(2026, 12, 6), "customer_id": "c1", "total": "10.00",
            "tax": "0", "currency": "USD", "line_items": [{"item_id": "w", "amount": "10.00", "quantity": "1"}]}
    credit = next(s for s in detailed_sales(sales, [], [back]) if not s.is_order)
    assert CREDIT.name("c1", credit.sales_rep) == "Elena Ruiz"  # not Miguel, who has the customer now


def test_every_page_of_a_large_company_is_read():
    accounts = [{"qb_customer_id": str(n), "assigned_rep_id": "u1"} for n in range(2500)]

    class Query:
        def __init__(self, rows): self.rows = rows
        def select(self, *_): return self
        def eq(self, *_): return self
        def order(self, _): return self
        def range(self, a, b): self.rows = self.rows[a:min(b + 1, a + 1000)]; return self
        def execute(self): return type("R", (), {"data": self.rows})()

    db = type("DB", (), {"table": lambda self, t: Query(accounts if t == "accounts" else [{"id": "u1", "full_name": "Elena"}])})()
    assert load_rep_credit(db, "co").name("2499", "") == "Elena"
