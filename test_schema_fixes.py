"""Regression tests for the schema/loader fixes found while checking the MoMA and Maven Fuzzy Factory data.
Run:  python -m unittest test_schema_fixes -v      (no GUI / tkinter needed)"""
import os
import tempfile
import unittest

import numpy as np
import pandas as pd

import loader
import relationship_engine as R


def edge(res, a, b):
    for e in res["tree"]:
        if {e["Table A"], e["Table B"]} == {a, b}:
            return e
    return None


def maven_like(n_orders=600, seed=0):
    rng = np.random.default_rng(seed)
    orders = pd.DataFrame({
        "order_id": range(1, n_orders + 1),
        "website_session_id": rng.permutation(np.arange(1, n_orders * 8 + 1))[:n_orders],
        "primary_product_id": rng.integers(1, 5, n_orders),
        "price_usd": rng.uniform(20, 120, n_orders).round(2)})
    items = []
    for oid in orders["order_id"]:
        for k in range(rng.choice([1, 2], p=[0.8, 0.2])):
            items.append((oid, int(rng.integers(1, 5)), k == 0))
    items = pd.DataFrame(items, columns=["order_id", "product_id", "is_primary_item"])
    items.insert(0, "order_item_id", range(1, len(items) + 1))
    refunded = items.sample(frac=0.05, random_state=1)           # refunds are a SMALL subset of items
    refunds = pd.DataFrame({"order_item_refund_id": range(1, len(refunded) + 1),
                            "order_item_id": refunded["order_item_id"].to_numpy(),
                            "order_id": refunded["order_id"].to_numpy(),
                            "refund_amount_usd": 10.0 + np.arange(len(refunded)) * 0.5})
    sessions = pd.DataFrame({"website_session_id": range(1, n_orders * 8 + 1),
                             "user_id": rng.integers(1, 3000, n_orders * 8),
                             "utm_source": rng.choice(["gsearch", "bsearch", "direct"], n_orders * 8)})
    pageviews = pd.DataFrame({"website_pageview_id": range(1, n_orders * 20 + 1),
                              "website_session_id": rng.integers(1, n_orders * 8 + 1, n_orders * 20),
                              "pageview_url": rng.choice(["/home", "/cart", "/thanks"], n_orders * 20)})
    products = pd.DataFrame({"product_id": [1, 2, 3, 4], "product_name": ["a", "b", "c", "d"]})
    return {"orders": orders, "order_items": items, "order_item_refunds": refunds,
            "website_sessions": sessions, "website_pageviews": pageviews, "products": products}


def moma_like(n_artists=400, n_works=3000, seed=1):
    rng = np.random.default_rng(seed)
    artists = pd.DataFrame({"ConstituentID": range(1, n_artists + 1),
                            "DisplayName": [f"Artist {i}" for i in range(1, n_artists + 1)],
                            "Nationality": rng.choice(["American", "French", "German"], n_artists)})
    ids = []
    for _ in range(n_works):
        k = rng.choice([1, 2, 3], p=[0.85, 0.1, 0.05])
        ids.append(", ".join(map(str, rng.choice(np.arange(1, n_artists + 1), k, replace=False))))
    works = pd.DataFrame({"ObjectID": range(5000, 5000 + n_works), "Title": [f"W{i}" for i in range(n_works)],
                          "ConstituentID": ids, "Medium": rng.choice(["Oil", "Print"], n_works)})
    snap = artists.sample(120, random_state=2).reset_index(drop=True)
    return {"Artists": artists, "Artworks": works, "Artists (2)": snap}


class TestTreeChoice(unittest.TestCase):
    def test_orders_attach_to_order_items_not_to_refunds(self):
        res = R.detect_all_relationships(maven_like())
        self.assertIsNotNone(edge(res, "order_items", "orders"))
        self.assertIsNone(edge(res, "order_item_refunds", "orders"))
        self.assertIsNotNone(edge(res, "order_items", "order_item_refunds"))
        self.assertIsNotNone(edge(res, "order_items", "products"))
        self.assertIsNotNone(edge(res, "orders", "website_sessions"))
        self.assertIsNotNone(edge(res, "website_sessions", "website_pageviews"))
        self.assertEqual(len(res["tree"]), 5)

    def test_partial_one_to_one_is_labelled_optional(self):
        res = R.detect_all_relationships(maven_like())
        self.assertEqual(edge(res, "order_items", "order_item_refunds")["Optional Cardinality"], "1:0..1")
        guide = R.generate_tableau_guide(res["tree"], res["disconnected"], res["junction_tables"])
        self.assertIn("1:0..1", guide)

    def test_subset_snapshot_hangs_on_its_parent_and_is_flagged(self):
        res = R.detect_all_relationships(moma_like())
        self.assertIsNotNone(edge(res, "Artists", "Artists (2)"))
        self.assertIsNone(edge(res, "Artworks", "Artists (2)"))
        self.assertEqual(res["redundant_tables"].get("Artists (2)"), "Artists")


class TestUnionGuard(unittest.TestCase):
    def test_same_schema_snapshot_is_not_a_union(self):
        res = R.detect_all_relationships(moma_like())
        self.assertEqual(res["union_candidates"], {})

    def test_real_append_tables_are_still_unioned(self):
        cols = lambda ids: pd.DataFrame({"Order ID": ids, "Customer": [f"c{i % 7}" for i in ids],
                                         "Region": ["E", "W"] * (len(ids) // 2), "Amount Paid": range(len(ids))})
        res = R.detect_all_relationships({"Orders": cols(list(range(1, 41))), "Orders Add-On": cols(list(range(100, 120)))})
        self.assertEqual(res["union_candidates"], {"Orders Add-On": "Orders"})


class TestMultiValuedKeys(unittest.TestCase):
    def test_multi_artist_ids_are_detected_and_warned(self):
        tabs = moma_like()
        res = R.detect_all_relationships(tabs)
        e = edge(res, "Artists", "Artworks")
        self.assertIsNotNone(e)
        self.assertTrue(e["Needs bridge table"])
        self.assertFalse(e["Needs INT/STR cast"])                      # casting "1, 2" would fail: do not suggest it
        self.assertTrue(any("bridge table" in w for w in e["Warnings"]))
        prof = res["profiles"]["Artworks"]["columns"]["ConstituentID"]
        multi_rows = int(tabs["Artworks"]["ConstituentID"].str.contains(",").sum())
        self.assertTrue(prof["is_multi_valued"])
        self.assertEqual(prof["multi_rows"], multi_rows)
        guide = R.generate_tableau_guide(res["tree"], res["disconnected"], res["junction_tables"])
        self.assertIn("bridge table", guide)

    def test_single_valued_key_has_no_warning(self):
        res = R.detect_all_relationships(maven_like())
        for e in res["tree"]:
            self.assertFalse(e["Needs bridge table"])

    def test_bridge_table_is_one_row_per_object_per_id(self):
        works = pd.DataFrame({"ObjectID": [1, 2, 3], "ConstituentID": ["10", "20, 30", "40, 50, 60"]})
        b = R.build_bridge_table(works, "ObjectID", "ConstituentID")
        self.assertEqual(len(b), 6)
        self.assertEqual(sorted(b[b["ObjectID"] == 3]["ConstituentID"]), [40, 50, 60])
        self.assertEqual(b["ConstituentID"].dtype, np.int64)

    def test_row_level_coverage_is_reported(self):
        a = pd.DataFrame({"Customer ID": range(1, 11), "Name": list("abcdefghij")})
        b = pd.DataFrame({"Order ID": range(1, 101),
                          "Customer ID": [1, 2, 3, 4, 5] * 10 + [91, 92, 93, 94, 95] * 10})   # half the rows dangle
        res = R.detect_all_relationships({"Customers": a, "Orders": b})
        e = edge(res, "Customers", "Orders")
        self.assertIsNotNone(e)
        self.assertAlmostEqual(e["Row Match B"] if e["Table B"] == "Orders" else e["Row Match A"], 0.5, places=2)
        self.assertTrue(any("50 of 100 rows" in w for w in e["Warnings"]))


class TestLoader(unittest.TestCase):
    def _load(self, df):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.csv")
            df.to_csv(p, index=False)
            return loader.smart_load_file(p)[0]

    def test_mixed_date_column_is_never_erased(self):
        df = pd.DataFrame({"Title": [f"W{i}" for i in range(400)], "ObjectID": range(400),
                           "Date": [str(1900 + i % 90) for i in range(100)] + ["1976-77", "c. 1964", "1930s", "1955"] * 75})
        t = self._load(df)
        self.assertEqual(int(t["df"]["Date"].isna().sum()), 0)
        self.assertIn("1976-77", set(t["df"]["Date"].astype(str)))
        self.assertTrue(any("Kept 'Date' as text" in line for line in t["report"]))

    def test_clean_numeric_column_is_still_converted(self):
        df = pd.DataFrame({"Item": list("abcde"), "Price": ["$1,000.50", "$20.00", "N/A", "$3.25", "$4.00"]})
        t = self._load(df)
        self.assertTrue(pd.api.types.is_numeric_dtype(t["df"]["Price"]))

    def test_real_total_row_is_removed(self):
        df = pd.DataFrame({"Region": ["East", "West", "North", "Grand Total"], "Sales": [10, 20, 30, 60], "Qty": [1, 2, 3, 6]})
        t = self._load(df)
        self.assertEqual(len(t["df"]), 3)

    def test_real_record_starting_with_total_is_kept(self):
        df = pd.DataFrame({"Title": ["Alpha", "Beta", "Total Eclipse"], "Year": [1999, 2001, 1999], "Medium": ["Oil", "Print", "Photo"]})
        self.assertEqual(len(self._load(df)["df"]), 3)
        df2 = pd.DataFrame({"Title": ["Alpha", "Beta", "Total Eclipse"], "Year": [1999, 2001, 2005]})
        self.assertEqual(len(self._load(df2)["df"]), 3)           # numbers present, but not column totals


if __name__ == "__main__":
    unittest.main()
