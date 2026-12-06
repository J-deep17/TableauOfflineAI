"""Regression tests for the schema-generator bugs fixed in v2 (run: python -m unittest test_regressions)."""
import unittest
import numpy as np
import pandas as pd
import relationship_engine as R
import engine


def pairs_of(res):
    return {frozenset((e["Table A"], e["Table B"])) for e in res["tree"]}


class TestRegressions(unittest.TestCase):
    def test_name_substring_bugs(self):
        p = R.profile_table("T", pd.DataFrame({
            "Candidate ID": ["a1", "a2"], "Amount Paid": [10, 20],
            "Order Date": ["2020-01-01", "2020-01-02"], "Timesheet ID": ["t1", "t2"]}))["columns"]
        self.assertEqual(p["Candidate ID"]["dtype_kind"], "string")      # not 'date'
        self.assertEqual(p["Timesheet ID"]["dtype_kind"], "string")      # not 'date'
        self.assertTrue(p["Amount Paid"]["is_measure"])                  # not an ID
        self.assertEqual(p["Order Date"]["dtype_kind"], "date")

    def test_job_id_does_not_match_job_role_id(self):
        a = pd.DataFrame({"Job ID": [1, 2, 3, 4, 5], "Job Name": list("abcde")})
        b = pd.DataFrame({"Job Role ID": [1, 2, 3, 4, 5, 6], "Role": list("abcdef")})
        self.assertEqual(R.detect_all_relationships({"Jobs": a, "Roles": b})["tree"], [])

    def test_abbreviated_key_names_match(self):
        cand = pd.DataFrame({"Candidate ID": [f"C{i}" for i in range(10)], "Nm": list("abcdefghij")})
        iv = pd.DataFrame({"Interview ID": range(20), "Cand ID": [f"C{i % 10}" for i in range(20)]})
        self.assertEqual(len(R.detect_all_relationships({"Candidates": cand, "Interviews": iv})["tree"]), 1)

    def test_measure_and_date_columns_never_join(self):
        a = pd.DataFrame({"Order Date": pd.date_range("2020-01-01", periods=6).astype(str), "Sales": [1.5, 2.5, 3.5, 4.5, 5.5, 6.5]})
        b = pd.DataFrame({"Order Date": pd.date_range("2020-01-01", periods=6).astype(str), "Sales": [1.5, 2.5, 3.5, 4.5, 5.5, 6.5]})
        self.assertEqual(R.detect_all_relationships({"A": a, "B": b})["tree"], [])

    def test_plain_categorical_columns_do_not_create_many_to_many(self):
        a = pd.DataFrame({"X": range(6), "Category": ["a", "b", "c"] * 2})
        b = pd.DataFrame({"Y": range(6), "Category": ["a", "b", "c"] * 2})
        self.assertEqual(R.detect_all_relationships({"A": a, "B": b})["tree"], [])

    def test_subset_lookup_table_still_connects(self):
        """Returns holds only a few orders (Order ID unique) - must still relate to Orders."""
        orders = pd.DataFrame({"Order ID": [f"O{i % 200}" for i in range(600)], "Sales": np.arange(600) * 1.5})
        returns = pd.DataFrame({"Order ID": [f"O{i}" for i in range(0, 200, 10)], "Returned": "Yes"})
        res = R.detect_all_relationships({"Orders": orders, "Returns": returns})
        self.assertEqual(len(res["tree"]), 1)

    def test_sibling_tables_link_to_parent_not_each_other(self):
        jp = pd.DataFrame({"Job ID": [f"JP{i}" for i in range(8)], "Title": list("abcdefgh")})
        cand = pd.DataFrame({"Candidate ID": [f"C{i}" for i in range(20)], "Job Position ID": [f"JP{i % 8}" for i in range(20)]})
        emp = pd.DataFrame({"Employee ID": [f"E{i}" for i in range(12)], "Job Position ID": [f"JP{i % 8}" for i in range(12)]})
        res = R.detect_all_relationships({"Job Position": jp, "Candidate": cand, "Employee": emp})
        self.assertEqual(pairs_of(res), {frozenset(("Job Position", "Candidate")), frozenset(("Job Position", "Employee"))})

    def test_union_member_gets_no_relationships_and_is_included_in_facts(self):
        def mk(n, s):
            return pd.DataFrame({"Row ID": range(s, s + n), "Order ID": [f"O{i}" for i in range(s, s + n)],
                                 "Ship Mode": ["x"] * n, "Customer ID": [f"C{i % 5}" for i in range(n)],
                                 "Region": ["East", "West"] * (n // 2), "Sales": [1.5 * i for i in range(n)]})
        people = pd.DataFrame({"Region": ["East", "West"], "Manager": ["a", "b"]})
        tabs = {"Orders": mk(20, 0), "Orders Add-On": mk(8, 100), "People": people}
        res = R.detect_all_relationships(tabs)
        self.assertEqual(res["union_candidates"], {"Orders Add-On": "Orders"})
        self.assertFalse(any("Add-On" in e["Table A"] + e["Table B"] for e in res["tree"]))
        facts, _ = engine.build_facts(tabs, res["tree"], "total sales")
        total = tabs["Orders"]["Sales"].sum() + tabs["Orders Add-On"]["Sales"].sum()
        self.assertIn(f"{total:.2f}", facts)

    def test_profile_exposes_primary_keys_for_ui(self):
        p = R.profile_table("T", pd.DataFrame({"Customer ID": ["a", "b", "c"], "Region": ["x", "x", "y"]}))
        self.assertEqual(p["primary_keys"], ["Customer ID"])

    def test_composite_not_built_from_names_or_dates(self):
        a = pd.DataFrame({"First Name": list("abcd"), "City": list("wxyz")})
        b = pd.DataFrame({"First Name": list("abcd"), "City": list("wxyz"), "Score": [1, 2, 3, 4]})
        self.assertEqual(R.detect_all_relationships({"A": a, "B": b})["tree"], [])

    def test_exam_formatter_catalog_and_validation(self):
        import exam_formatter
        self.assertGreater(len(exam_formatter.FORMULAS), 15)
        # Check formula fields validation
        active = {"Sales", "Order Date", "Customer ID"}
        pm = next(f for f in exam_formatter.FORMULAS if f["name"] == "Profit Margin %")
        code, label = exam_formatter.validate_formula_fields(pm, active)
        self.assertEqual(code, "missing")
        self.assertIn("Profit", label)

        rk = next(f for f in exam_formatter.FORMULAS if "Rank" in f["name"])
        code, label = exam_formatter.validate_formula_fields(rk, active)
        self.assertEqual(code, "table_calc")
        self.assertIn("Compute Using", label)

    def test_exam_formatter_steps_and_formula_extraction(self):
        import exam_formatter
        sample = (
            "### QUESTION\nTop 5 cities\n\n"
            "### FIELDS TO USE\n* Dimension: `City`\n* Measure: `Sales` (SUM)\n\n"
            "### STEP-BY-STEP SOLUTION\n"
            "1. Drag `City` -> Rows.\n"
            "2. Drag `Sales` -> Columns.\n"
            "3. Set Marks to Bar.\n\n"
            "### FINAL RESULT\n5 cities ranked.\n\n"
            "### CALCULATED FIELD\n"
            "Field Name: Ratio\n"
            "Formula:\n```tableau\nSUM([Profit]) / SUM([Sales])\n```\n"
            "Steps:\n1. Create calc field.\n\n"
            "### EXAM TIP\nRemember to sort."
        )
        steps = exam_formatter.extract_steps(sample)
        self.assertIn("1. Drag City", steps)
        self.assertIn("2. Drag Sales", steps)
        self.assertIn("3. Set Marks to Bar", steps)

        f_txt = exam_formatter.extract_formula(sample)
        self.assertEqual(f_txt, "SUM([Profit]) / SUM([Sales])")

        clean = exam_formatter.extract_clean_text(sample)
        self.assertNotIn("###", clean)
        self.assertNotIn("```", clean)

    def test_llm_prompt_structure(self):
        import llm
        p = llm.build_prompt("What is total sales?", "Sales facts")
        self.assertIn("### QUESTION", p)
        self.assertIn("### FIELDS TO USE", p)
        self.assertIn("### STEP-BY-STEP SOLUTION", p)
        self.assertIn("### FINAL RESULT", p)
        self.assertIn("### CALCULATED FIELD", p)
        self.assertIn("### EXAM TIP", p)

    def test_ai_schema_prompt_and_extraction(self):
        import llm
        orders = pd.DataFrame({
            "Order ID": ["CA-100", "CA-101", "CA-102"],
            "Customer ID": ["C-1", "C-2", "C-1"],
            "Sales": [120.5, 45.0, 310.2],
            "Order Date": ["2023-01-01", "2023-01-02", "2023-01-03"],
        })
        customers = pd.DataFrame({
            "Customer ID": ["C-1", "C-2", "C-3"],
            "Customer Name": ["Alice", "Bob", "Charlie"],
            "Segment": ["Consumer", "Corporate", "Home Office"],
        })
        tables = {"Orders": orders, "Customers": customers}
        
        # 1. Test Prompt Building
        prompt = llm.build_schema_prompt(tables)
        self.assertIn("TABLE: Orders", prompt)
        self.assertIn("TABLE: Customers", prompt)
        self.assertIn("[Order ID]", prompt)
        self.assertIn("[Customer ID]", prompt)
        self.assertIn("Primary Key Candidate", prompt)
        self.assertIn("Samples:", prompt)
        self.assertIn("```json", prompt)

        # 2. Test Model Extraction from AI response
        ai_response = (
            "### 1. TABLE ROLES & BUSINESS GRAIN\n"
            "* **Orders**: Fact table of transactions. Grain: 1 line per order item.\n"
            "* **Customers**: Dimension table. Grain: 1 row per unique customer.\n\n"
            "### 2. LOGICAL RELATIONSHIPS & BUSINESS LOGIC\n"
            "* **Orders <---> Customers**\n"
            "  * Relating Fields: Orders.[Customer ID] = Customers.[Customer ID]\n"
            "  * Business Logic: Links sales transactions to customer demographic attributes.\n\n"
            "### 5. STRUCTURED SCHEMA DEFINITION\n"
            "```json\n"
            "[\n"
            "  {\n"
            "    \"Table A\": \"Orders\",\n"
            "    \"Field A\": \"[Customer ID]\",\n"
            "    \"Table B\": \"Customers\",\n"
            "    \"Field B\": \"[Customer ID]\",\n"
            "    \"Cardinality\": \"MANY-to-ONE\",\n"
            "    \"Reason\": \"Orders link to customer master\"\n"
            "  }\n"
            "]\n"
            "```\n"
        )
        tree = llm.extract_schema_model(ai_response, tables)
        self.assertEqual(len(tree), 1)
        self.assertEqual(tree[0]["Table A"], "Orders")
        self.assertEqual(tree[0]["Field A"], "Customer ID")
        self.assertEqual(tree[0]["Table B"], "Customers")
        self.assertEqual(tree[0]["Field B"], "Customer ID")
        self.assertEqual(tree[0]["Cardinality"], "MANY-to-ONE")
        self.assertEqual(tree[0]["MANY side"], "Orders")
        self.assertEqual(tree[0]["Status"], "Confirmed")

        # 3. Test malformed response returns empty list safely
        self.assertEqual(llm.extract_schema_model("No schema here", tables), [])
        self.assertEqual(llm.extract_schema_model("```json\n{not a list}\n```", tables), [])

    def test_formula_extraction_fallbacks(self):
        import exam_formatter
        # Case 1: Plain formula line without code block or backticks
        txt1 = "Here is the calculation:\nFormula: SUM([Profit]) / SUM([Sales])\nDone."
        self.assertEqual(exam_formatter.extract_formula(txt1), "SUM([Profit]) / SUM([Sales])")

        # Case 2: Multiline formula in CALCULATED FIELD section without backticks
        txt2 = (
            "### CALCULATED FIELD\n"
            "Field Name: Customer Category\n"
            "Formula:\n"
            "IF SUM([Sales]) > 1000 THEN 'High'\n"
            "ELSE 'Low'\n"
            "END\n\n"
            "### EXAM TIP\nPlace on Rows."
        )
        self.assertEqual(
            exam_formatter.extract_formula(txt2),
            "IF SUM([Sales]) > 1000 THEN 'High'\nELSE 'Low'\nEND"
        )

        # Case 3: Fenced code block without section headers (typical in follow-up chat)
        txt3 = (
            "Sure! Here is the formula you need to copy into Tableau:\n\n"
            "```\n"
            "{ FIXED [Region] : AVG([Sales]) }\n"
            "```\n\n"
            "This fixes the level of detail."
        )
        self.assertEqual(
            exam_formatter.extract_formula(txt3),
            "{ FIXED [Region] : AVG([Sales]) }"
        )

    def test_chat_formatting_and_clear(self):
        import tkinter as tk
        import exam_formatter
        root = tk.Tk()
        root.withdraw()
        txt = tk.Text(root)
        exam_formatter.configure_exam_tags(txt)

        # Append user message
        exam_formatter.append_user_message(txt, "How do I do Top 10 Customers?", "12:00")
        content1 = txt.get("1.0", "end")
        self.assertIn("You [12:00]:", content1)
        self.assertIn("How do I do Top 10 Customers?", content1)

        # Append assistant response
        exam_formatter.append_assistant_message(txt, "### TASK\nShow Top 10 Customers.\n\n### STEPS\n1. Drag Customer Name to Rows.")
        content2 = txt.get("1.0", "end")
        self.assertIn("Tableau Exam Helper:", content2)
        self.assertIn("Show Top 10 Customers", content2)
        self.assertIn("1. Drag Customer Name to", content2)
        self.assertIn("Rows", content2)

        root.destroy()

    def test_no_raw_table_dump_and_norm_series_and_null_pk_merge(self):
        orders = pd.DataFrame({
            "Order ID": [f"O{i}" for i in range(40)],
            "Region ID": ["1E5" if i % 2 == 0 else "R2" for i in range(40)],
            "Sales": [10.0 + i for i in range(40)],
        })
        # Small 15-row lookup table with 2 NaN keys + unique non-null keys
        regions = pd.DataFrame({
            "Region ID": ["1E5", "R2"] + [f"R{i}" for i in range(3, 14)] + [None, None],
            "Region Name": ["East", "West"] + [f"SENTINEL_ROW_{i}" for i in range(3, 14)] + ["Blank1", "Blank2"],
        })
        res = R.detect_all_relationships({"Orders": orders, "Regions": regions})
        facts, _ = engine.build_facts({"Orders": orders, "Regions": regions}, res["tree"], "sales by region", max_chars=2500)
        # Must NOT dump full 15-row table or later sentinel rows
        self.assertNotIn("all 15 rows", facts)
        self.assertNotIn("SENTINEL_ROW_13", facts)
        # Must ALWAYS retain schema metadata & max 3 sample rows
        self.assertIn("TABLES, FIELDS & SAMPLE ROWS", facts)
        self.assertLessEqual(facts.count("Sample:"), 6)

        # norm_series must preserve scientific-looking string IDs and floats
        ns = engine.norm_series(pd.Series(["1E5", "1.2", "007"]))
        self.assertEqual(list(ns), ["1e5", "1.2", "7"])

        # build_merged must still merge Regions despite 2 NaN keys in Regions
        merged, _order = engine.build_merged({"Orders": orders, "Regions": regions}, res["tree"])
        self.assertIn("Region Name", merged.columns)

    def test_exact_uniqueness_cardinality_and_join_comparison(self):
        # 98% unique column (2 duplicates out of 100) must NOT be treated as a unique Primary Key
        dups = pd.DataFrame({
            "Customer ID": [f"C{i}" for i in range(98)] + ["C0", "C1"],
            "Segment": ["Consumer"] * 100,
        })
        prof = R.profile_table("Customers", dups)
        self.assertEqual(prof["primary_keys"], [])
        self.assertIn("Customer ID", prof["foreign_keys"])

        # Partial overlap 1:M -> Logical vs Physical Join analysis populated
        orders = pd.DataFrame({
            "Order ID": [f"O{i % 50}" for i in range(150)],
            "Sales": [25.0] * 150,
        })
        returns = pd.DataFrame({
            "Order ID": [f"O{i}" for i in range(0, 50, 5)] + ["O999"],
            "Returned": ["Yes"] * 11,
        })
        res = R.detect_all_relationships({"Orders": orders, "Returns": returns})
        self.assertEqual(len(res["tree"]), 1)
        edge = res["tree"][0]
        self.assertEqual(edge["Cardinality"], "ONE-to-MANY")
        self.assertIn("Recommended Model", edge)
        self.assertIn("Logical Relationship", edge["Recommended Model"])
        self.assertIn("Inner Join", edge["Join Comparison"])
        self.assertIn("Left Join", edge["Join Comparison"])
        self.assertIn("Full Outer", edge["Join Comparison"])

        # 1:1 cardinality
        a = pd.DataFrame({"Employee ID": [f"E{i}" for i in range(10)], "Name": [f"N{i}" for i in range(10)]})
        b = pd.DataFrame({"Employee ID": [f"E{i}" for i in range(10)], "Badge": [f"B{i}" for i in range(10)]})
        res11 = R.detect_all_relationships({"Emp": a, "Badge": b})
        self.assertEqual(res11["tree"][0]["Cardinality"], "ONE-to-ONE")
        self.assertEqual(res11["tree"][0]["Directional Cardinality"], "1:1")

        # M:M cardinality on shared ID
        m1 = pd.DataFrame({"Order ID": ["O1", "O1", "O2", "O2", "O3"], "Tag": list("abcde")})
        m2 = pd.DataFrame({"Order ID": ["O1", "O2", "O2", "O3", "O3"], "Note": list("vwxyz")})
        resmm = R.detect_all_relationships({"M1": m1, "M2": m2})
        self.assertEqual(resmm["tree"][0]["Cardinality"], "MANY-to-MANY")
        self.assertEqual(resmm["tree"][0]["Directional Cardinality"], "M:M")

    def test_loader_twb_twbx_and_percent_and_no_cost_sales(self):
        import os
        import tempfile
        import zipfile
        import loader

        # Percent parsing and Cost * Qty protection
        raw_df = pd.DataFrame([
            ["Item", "Quantity", "Unit Cost", "Discount Rate"],
            ["Widget", "2", "10.00", "15%"],
            ["Gadget", "3", "20.00", "25%"],
        ])
        cleaned, _log = loader.clean_dataframe(raw_df, table_label="test")
        self.assertNotIn("Total Sales", cleaned.columns)
        self.assertAlmostEqual(cleaned["Discount Rate"].iloc[0], 0.15, places=4)

        twb_xml = """<?xml version='1.0' encoding='utf-8' ?>
<workbook>
  <datasources>
    <datasource name='Parameters'>
      <column caption='Top N' datatype='integer' name='[Parameter 1]' param-domain-type='range' value='5' />
    </datasource>
    <datasource caption='Superstore' name='federated.1'>
      <connection class='federated'>
        <relation join='left' type='join'>
          <clause type='join'>
            <expression op='='>
              <expression op='[Orders].[Order ID]' />
              <expression op='[Returns].[Order ID]' />
            </expression>
          </clause>
          <relation name='Orders' table='[Orders$]' type='table' />
          <relation name='Returns' table='[Returns$]' type='table' />
        </relation>
        <metadata-records>
          <metadata-record class='column'>
            <local-name>[Order ID]</local-name>
            <local-type>string</local-type>
            <parent-name>[Orders]</parent-name>
          </metadata-record>
          <metadata-record class='column'>
            <local-name>[Sales]</local-name>
            <local-type>real</local-type>
            <parent-name>[Orders]</parent-name>
          </metadata-record>
          <metadata-record class='column'>
            <local-name>[Returned]</local-name>
            <local-type>string</local-type>
            <parent-name>[Returns]</parent-name>
          </metadata-record>
        </metadata-records>
      </connection>
      <column caption='Profit Ratio' datatype='real' name='[Calculation_111]' role='measure' type='quantitative'>
        <calculation class='tableau' formula='SUM([Profit]) / SUM([Sales])' />
      </column>
      <column caption='Double Ratio' datatype='real' name='[Calculation_222]' role='measure' type='quantitative'>
        <calculation class='tableau' formula='[Calculation_111] * 2' />
      </column>
      <_.fcp.ObjectModelEncapsulateLegacy.true...object-graph>
        <objects>
          <object caption='Orders' id='obj_1' />
          <object caption='People' id='obj_2' />
        </objects>
        <relationships>
          <relationship>
            <expression op='='>
              <expression op='[Region]' />
              <expression op='[Region]' />
            </expression>
            <first-end-point object-id='obj_1' />
            <second-end-point object-id='obj_2' />
          </relationship>
        </relationships>
      </_.fcp.ObjectModelEncapsulateLegacy.true...object-graph>
    </datasource>
  </datasources>
  <worksheets>
    <worksheet name='Sales Overview' />
  </worksheets>
</workbook>
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            twb_path = os.path.join(tmpdir, "sample.twb")
            with open(twb_path, "w", encoding="utf-8") as f:
                f.write(twb_xml)

            wb = loader.parse_tableau_workbook(twb_path)
            self.assertEqual(wb["worksheets"], ["Sales Overview"])
            self.assertEqual(wb["parameters"][0]["name"], "Top N")
            ds = wb["datasources"][0]
            self.assertEqual(ds["joins"][0]["join_type"], "LEFT")
            self.assertEqual(ds["joins"][0]["on"], [("Order ID", "Order ID")])
            self.assertEqual(ds["logical_relationships"][0]["left_table"], "Orders")
            self.assertEqual(ds["logical_relationships"][0]["right_table"], "People")
            calcs = {c["name"]: c["formula"] for c in ds["calculated_fields"]}
            self.assertEqual(calcs["Double Ratio"], "[Profit Ratio] * 2")

            twb_tables = loader.smart_load_file(twb_path)
            self.assertTrue(any(t["name"] == "Orders" and t.get("is_schema_only") for t in twb_tables))

            # Now test .twbx containing both sample.twb and embedded Data/Orders.csv
            twbx_path = os.path.join(tmpdir, "packaged.twbx")
            with zipfile.ZipFile(twbx_path, "w") as zf:
                zf.writestr("sample.twb", twb_xml)
                zf.writestr("Data/Orders.csv", "Order ID,Region,Sales\nO1,West,100\nO2,East,200\n")

            twbx_tables = loader.smart_load_file(twbx_path)
            orders_entry = next(t for t in twbx_tables if t["name"] == "Orders")
            self.assertEqual(len(orders_entry["df"]), 2)
            self.assertIn("workbook_info", orders_entry)

    def test_llm_payload_sse_error_think_strip_and_timeout(self):
        import io
        import time
        from unittest import mock
        import llm

        self.assertEqual(llm._normalize_base_url("http://localhost:1234"), "http://localhost:1234/v1")
        self.assertEqual(llm._normalize_base_url("http://localhost:1234/v1/"), "http://localhost:1234/v1")

        payload = llm.build_chat_payload("qwen-local", [{"role": "user", "content": "hi"}], 1200)
        self.assertEqual(payload["model"], "qwen-local")
        self.assertEqual(payload["max_tokens"], 1200)
        self.assertTrue(payload["stream"])

        err_parsed = llm._parse_sse_chunk('{"error": {"message": "Context length exceeded"}}')
        self.assertEqual(err_parsed["error"], "Context length exceeded")

        vis, think = llm.strip_think_tags("<think>internal chain</think>\n### QUESTION\nTest")
        self.assertEqual(vis, "### QUESTION\nTest")
        self.assertEqual(think, "internal chain")

        # Offline mock stream returning an SSE error object
        fake_stream = io.BytesIO(b'data: {"error": {"message": "Model unloaded"}}\n\n')
        fake_resp = mock.MagicMock()
        fake_resp.__enter__.return_value = fake_stream
        fake_resp.__exit__.return_value = False
        with mock.patch("llm._request", return_value=fake_resp):
            st = llm.start([{"role": "user", "content": "q"}], "http://localhost:1234", "", "m", 500, 10)
            for _ in range(40):
                if st["done"]:
                    break
                time.sleep(0.02)
            self.assertTrue(st["done"])
            self.assertIn("Model unloaded", st["error"])

    def test_lod_table_calc_ooo_facts_and_schema_summary(self):
        import exam_formatter
        df = pd.DataFrame({
            "Order ID": ["O1", "O1", "O2", "O3", "O4", "O5"],
            "Customer ID": ["C1", "C1", "C2", "C3", "C4", "C5"],
            "Region": ["West", "West", "West", "East", "East", "East"],
            "Sub-Category": ["Chairs", "Phones", "Binders", "Chairs", "Phones", "Paper"],
            "Order Date": ["2023-01-10", "2023-01-10", "2023-02-15", "2023-03-01", "2024-01-05", "2024-02-01"],
            "Sales": [200.0, 300.0, 150.0, 400.0, 50.0, 75.0],
        })
        facts, _ = engine.build_facts(
            {"Orders": df}, [],
            "What are the Top 2 Sub-Categories in West and average FIXED sales per customer with running total rank?"
        )
        self.assertIn("LOD MULTI-LEVEL FACTS", facts)
        self.assertIn("FIXED [Customer ID]", facts)
        self.assertIn("TABLE CALCULATION FACTS", facts)
        self.assertIn("Running_Sum", facts)
        self.assertIn("FILTERED CONTEXT ([Region] = 'West')", facts)
        self.assertIn("TABLEAU ORDER OF OPERATIONS", facts)

        # Schema summary rows before Solve
        rows = engine.build_schema_summary_rows({"Orders": df}, {"tree": [], "profiles": {}, "union_candidates": {}})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["rows"], 6)
        self.assertEqual(rows[0]["cols"], 6)
        self.assertIn("FK:", rows[0]["keys"])

        # exam_formatter Order of Operations header + formula stop
        md = (
            "### CALCULATED FIELD\n"
            "Field Name: Cust Sales\n"
            "Formula:\n```tableau\n{ FIXED [Customer ID] : SUM([Sales]) }\n```\n\n"
            "### ORDER OF OPERATIONS\n"
            "Add [Region] to Context so it executes before FIXED LOD.\n\n"
            "### EXAM TIP\nContext pills turn gray."
        )
        self.assertEqual(exam_formatter.extract_formula(md), "{ FIXED [Customer ID] : SUM([Sales]) }")

    def test_ui_schema_summary_widget_smoke(self):
        import TableauOfflineAI as app_mod
        app = app_mod.App()
        app.withdraw()
        try:
            df = pd.DataFrame({"Order ID": ["O1", "O2"], "Sales": [10.0, 20.0]})
            app.all_tables["Orders"] = df
            app.cleaning_reports["Orders"] = ["OK"]
            app.table_meta["Orders"] = {"source_path": "orders.csv", "raw_shape": (2, 2), "clean_shape": (2, 2)}
            app.tbl_list.insert("end", "Orders")
            app.tbl_list.selection_set("end")
            app._on_table_select()
            children = app.schema_tv.get_children()
            self.assertEqual(list(children), ["Orders"])
            vals = app.schema_tv.item("Orders", "values")
            self.assertEqual(vals[0], "Orders")
            self.assertEqual(str(vals[2]), "2")

            # Verify Exam Assistant chat input and Send/Solve button are never clipped off-screen
            app.nb.select(1)
            app.geometry("1180x680+50+50")
            app.deiconify()
            app.update_idletasks()
            app.update()
            win_bottom = app.winfo_rooty() + app.winfo_height()
            self.assertGreater(app.q_txt.winfo_height(), 20)
            self.assertLessEqual(app.q_txt.winfo_rooty() + app.q_txt.winfo_height(), win_bottom)
            self.assertLessEqual(app.solve_btn.winfo_rooty() + app.solve_btn.winfo_height(), win_bottom)
            self.assertLessEqual(app.status_lbl.winfo_rooty() + app.status_lbl.winfo_height(), win_bottom)
        finally:
            app.destroy()

    def test_concise_tableau_guide_default(self):
        orders = pd.DataFrame({
            "Order ID": ["O1", "O2", "O3", "O4"],
            "Customer ID": ["C1", "C1", "C2", "C2"],
            "Sales": [10.0, 20.0, 30.0, 40.0],
        })
        customers = pd.DataFrame({
            "Customer ID": ["C1", "C2"],
            "Name": ["Alice", "Bob"],
        })
        res = R.detect_all_relationships({"Orders": orders, "Customers": customers})
        short_guide = engine.guide_text(res["tree"], res["disconnected"], res["junction_tables"])
        self.assertIn("Base table: Orders", short_guide)
        self.assertIn("1. Drag Customers next to Orders", short_guide)
        self.assertNotIn("Key Uniqueness:", short_guide)
        self.assertNotIn("Logical vs Physical Join:", short_guide)
        self.assertLessEqual(len(short_guide.splitlines()), 6)

        long_guide = engine.guide_text(res["tree"], res["disconnected"], res["junction_tables"], detailed=True)
        self.assertIn("Key Uniqueness:", long_guide)

    def test_dark_mode_theme_switching(self):
        import TableauOfflineAI as app_mod
        import exam_formatter
        app = app_mod.App()
        app.withdraw()
        try:
            app.apply_theme("dark")
            self.assertTrue(app.dark_mode)
            self.assertEqual(app.cfg["theme"], "dark")
            self.assertEqual(app.ans_txt.cget("background"), app_mod.DARK_PALETTE["surface"])
            self.assertEqual(app.q_txt.cget("background"), app_mod.DARK_PALETTE["surface"])
            self.assertEqual(app.canvas.cget("background"), app_mod.DARK_PALETTE["canvas_bg"])
            self.assertEqual(app.tbl_list.cget("background"), app_mod.DARK_PALETTE["surface"])
            if hasattr(app, "menubar_bar"):
                self.assertEqual(app.menubar_bar.cget("background"), app_mod.DARK_PALETTE["menu_bg"])
            self.assertTrue(getattr(app.ans_txt, "_exam_dark_mode", False))
            self.assertEqual(app.ans_txt.tag_cget("base", "foreground"), "#e6edf3")

            exam_formatter.append_user_message(app.ans_txt, "Test dark message", "14:00")
            self.assertTrue(getattr(app.ans_txt, "_exam_dark_mode", False))

            app.apply_theme("light")
            self.assertFalse(app.dark_mode)
            self.assertEqual(app.cfg["theme"], "light")
            self.assertEqual(app.ans_txt.cget("background"), app_mod.LIGHT_PALETTE["surface"])
            self.assertEqual(app.ans_txt.tag_cget("base", "foreground"), "#1f2328")
        finally:
            app.destroy()

    def test_hardware_recommendations_and_preset(self):
        import TableauOfflineAI as app_mod
        self.assertEqual(app_mod.recommend_hardware_tier(8, 0.0, False), "entry")
        self.assertEqual(app_mod.recommend_hardware_tier(24, 6.0, False), "mid")
        self.assertEqual(app_mod.recommend_hardware_tier(32, 12.0, False), "high")
        self.assertEqual(app_mod.recommend_hardware_tier(64, 24.0, False), "workstation")
        self.assertEqual(app_mod.recommend_hardware_tier(16, 11.2, True), "mid")
        self.assertEqual(app_mod.recommend_hardware_tier(36, 25.2, True), "high")
        self.assertEqual(app_mod.recommend_hardware_tier(64, 44.8, True), "workstation")

        txt = app_mod.format_hardware_recommendation(
            "mid",
            specs={"os": "Windows", "ram_gb": 23.7, "cpu_cores": 16, "gpu_name": "RTX 4050", "vram_gb": 6.0, "is_apple_silicon": False}
        )
        self.assertIn("Qwen 2.5 7B Instruct", txt)
        self.assertIn("Max Concurrent Predictions: 1", txt)

        app = app_mod.App()
        app.withdraw()
        try:
            app.v_hw_tier.set(app_mod.HARDWARE_TIERS["entry"]["label"])
            app._render_hw_guide()
            guide = app.hw_guide_txt.get("1.0", "end")
            self.assertIn("Qwen 2.5 3B Instruct", guide)

            app.v_hw_tier.set(app_mod.HARDWARE_TIERS["mid"]["label"])
            app._apply_hw_preset()
            self.assertEqual(app.v_max.get(), str(app_mod.HARDWARE_TIERS["mid"]["app_preset"]["max_tokens"]))
            self.assertEqual(app.v_facts.get(), str(app_mod.HARDWARE_TIERS["mid"]["app_preset"]["facts_budget"]))
            self.assertEqual(app.v_to.get(), str(app_mod.HARDWARE_TIERS["mid"]["app_preset"]["timeout"]))
        finally:
            app.destroy()

    def test_ui_bridge_table_warning_and_csv_export(self):
        import tempfile
        import os
        import TableauOfflineAI as app_mod

        app = app_mod.App()
        app.withdraw()
        try:
            artists = pd.DataFrame({
                "ConstituentID": [1, 2, 3, 4],
                "DisplayName": ["A1", "A2", "A3", "A4"],
            })
            artworks = pd.DataFrame({
                "ObjectID": [100, 101, 102, 103],
                "Title": ["W1", "W2", "W3", "W4"],
                "ConstituentID": ["1", "2, 3", "3, 4", "1, 4"],
            })
            app.all_tables["Artists"] = artists
            app.all_tables["Artworks"] = artworks
            app.cleaning_reports["Artists"] = ["OK"]
            app.cleaning_reports["Artworks"] = ["OK"]
            app.table_meta["Artists"] = {"source_path": "artists.csv", "raw_shape": artists.shape, "clean_shape": artists.shape}
            app.table_meta["Artworks"] = {"source_path": "artworks.csv", "raw_shape": artworks.shape, "clean_shape": artworks.shape}
            app.tbl_list.insert("end", "Artists", "Artworks")
            app.tbl_list.selection_set(0, "end")
            app._on_table_select()
            app.update_idletasks()

            self.assertEqual(str(app.export_bridge_btn.cget("state")), "normal")
            warn_text = app.model_warn_lbl.cget("text")
            self.assertIn("bridge table", warn_text)
            self.assertEqual(app.model_warn_bar.winfo_manager(), "pack")

            cands = app._bridge_candidates()
            self.assertEqual(len(cands), 1)
            self.assertEqual(cands[0]["table"], "Artworks")
            self.assertEqual(cands[0]["object_col"], "ObjectID")
            self.assertEqual(cands[0]["multi_col"], "ConstituentID")

            with tempfile.TemporaryDirectory() as d:
                out_csv = os.path.join(d, "bridge.csv")
                saved = app.export_bridge_table(out_path=out_csv)
                self.assertEqual(saved, out_csv)
                bridge_df = pd.read_csv(out_csv)
                self.assertEqual(list(bridge_df.columns), ["ObjectID", "ConstituentID"])
                self.assertEqual(len(bridge_df), 7)
                self.assertTrue(any("Exported bridge table" in line for line in app.cleaning_reports["Artworks"]))
        finally:
            app.destroy()

    def test_twbx_generation_roundtrip_and_ui(self):
        import os
        import tempfile
        import xml.etree.ElementTree as ET
        import zipfile
        import loader
        import twbx_builder
        import TableauOfflineAI as app_mod

        orders = pd.DataFrame({
            "Order ID": ["O1", "O2", "O3", "O4"],
            "Customer ID": ["C1", "C1", "C2", "C3"],
            "Order Date": pd.to_datetime(["2024-01-01", "2024-02-01", "2024-03-01", "2024-04-01"]),
            "Category": ["Candy", "Choc", "Candy", "Choc"],
            "Sales": [100.0, 200.0, 150.0, 250.0],
            "Profit": [25.0, 40.0, 30.0, 60.0],
        })
        customers = pd.DataFrame({
            "Customer ID": ["C1", "C2", "C3"],
            "Region": ["East", "West", "East"],
        })
        answer_md = (
            "### QUESTION\nShow total Sales by Category colored by Region.\n\n"
            "### FIELDS TO USE\n* Dimension: `[Category]`\n* Measure: `[Sales]` (SUM)\n\n"
            "### STEP-BY-STEP SOLUTION\n"
            "1. Drag `[Category]` -> Rows.\n"
            "2. Drag `[Sales]` -> Columns.\n"
            "3. Set Marks to Bar.\n"
            "4. Drag `[Region]` -> Color.\n\n"
            "### CALCULATED FIELD\n"
            "Field Name: Profit Ratio\n"
            "Formula:\n```tableau\nSUM([Profit]) / SUM([Sales])\n```\n"
        )

        with tempfile.TemporaryDirectory() as d:
            out_twbx = os.path.join(d, "generated_exam.twbx")
            res = twbx_builder.generate_twbx(
                out_twbx,
                {"Orders": orders, "Customers": customers},
                question="Show total Sales by Category",
                answer_md=answer_md,
            )
            self.assertEqual(res["relationships"], 1)
            self.assertIn("Profit Ratio", res["calculated_fields"])
            self.assertGreaterEqual(len(res["worksheets"]), 2)
            self.assertEqual(res["dashboards"], ["Tableau Offline AI Dashboard"])

            # Verify valid ZIP & XML structure + round-trip via loader.smart_load_file
            with zipfile.ZipFile(out_twbx, "r") as zf:
                names = zf.namelist()
                self.assertIn("generated_exam.twb", names)
                self.assertIn("Data/Orders.csv", names)
                self.assertIn("Data/Customers.csv", names)
                root = ET.fromstring(zf.read("generated_exam.twb"))
                manifest_tags = [ch.tag for ch in root.find("./document-format-change-manifest")]
                self.assertIn("_.fcp.ObjectModelEncapsulateLegacy.true...ObjectModelEncapsulateLegacy", manifest_tags)
                self.assertNotIn("_.fcp.ObjectModelEncapsulateLegacy.true...object-graph", manifest_tags)
                self.assertGreaterEqual(len(root.findall("./worksheets/worksheet")), 2)
                self.assertEqual(len(root.findall("./dashboards/dashboard")), 1)
                self.assertTrue(root.findall(".//datasource-dependencies"))

            loaded = loader.smart_load_file(out_twbx)
            loaded_names = {item["name"] for item in loaded}
            self.assertEqual(loaded_names, {"Orders", "Customers"})
            wb_info = loaded[0]["workbook_info"]
            ds = wb_info["datasources"][0]
            self.assertEqual(len(ds["logical_relationships"]), 1)
            self.assertTrue(any(cf["name"] == "Profit Ratio" for cf in ds["calculated_fields"]))

            # Also verify auto-bridging in twbx_builder when multi-valued IDs exist
            artists = pd.DataFrame({"ConstituentID": [1, 2, 3], "Name": ["A1", "A2", "A3"]})
            artworks = pd.DataFrame({"ObjectID": [10, 11], "ConstituentID": ["1, 2", "2, 3"], "Title": ["T1", "T2"]})
            moma_twbx = os.path.join(d, "moma_bridged.twbx")
            moma_res = twbx_builder.generate_twbx(moma_twbx, {"Artists": artists, "Artworks": artworks})
            self.assertTrue(any(t.endswith("_Bridge") for t in moma_res["tables"]))
            self.assertEqual(moma_res["relationships"], 2)

            # UI smoke test for build_and_open_twbx
            app = app_mod.App()
            app.withdraw()
            try:
                app.all_tables["Orders"] = orders
                app.all_tables["Customers"] = customers
                app.table_meta["Orders"] = {"source_path": "orders.csv", "raw_shape": orders.shape, "clean_shape": orders.shape}
                app.table_meta["Customers"] = {"source_path": "cust.csv", "raw_shape": customers.shape, "clean_shape": customers.shape}
                app.tbl_list.insert("end", "Orders", "Customers")
                app.tbl_list.selection_set(0, "end")
                app._on_table_select()
                app.raw_answer = answer_md
                ui_twbx = os.path.join(d, "ui_out.twbx")
                ui_res = app.build_and_open_twbx(out_path=ui_twbx, auto_open=False)
                self.assertIsNotNone(ui_res)
                self.assertTrue(os.path.exists(ui_twbx))
            finally:
                app.destroy()


if __name__ == "__main__":
    unittest.main()

