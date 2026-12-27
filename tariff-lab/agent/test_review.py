import copy
import unittest
from review import approve, baseline, canonical, case_data, explain, packet, reference, scenario, score

class ReviewTest(unittest.TestCase):
    def receipt(self,case):
        return approve(packet(case,reference(case),"reference"),True)
    def inputs(self,unit):
        return {"unit":unit,"capacity":100000,"peak":60000,"prior_history":[95000]+[30000]*10,
                "assumed_demand_rate":10,"confirmed_applicable":True}
    def test_reference_complete(self):
        for case in ("indiana","kentucky","missouri"):
            p=packet(case,reference(case),"reference")
            self.assertTrue(score(p)["complete"])
            self.assertEqual(len(explain(p)),8)
            self.assertFalse(score(packet(case,baseline(case),"baseline"))["complete"])
    def test_unknown_source_id(self):
        bad=reference("indiana")
        bad["floor"]=["invented"]
        with self.assertRaises(ValueError):canonical("indiana",bad)
    def test_missing_field_stops(self):
        bad=reference("kentucky")
        bad["exit"]=[]
        with self.assertRaises(ValueError):approve(packet("kentucky",bad,"model"),True)
    def test_wrong_but_real_citation_stops(self):
        bad=reference("kentucky")
        bad["ratchet"]=[case_data("kentucky")["clauses"][0]["id"]]
        with self.assertRaises(ValueError):approve(packet("kentucky",bad,"model"),True)
    def test_no_review(self):
        with self.assertRaises(ValueError):approve(packet("indiana",reference("indiana"),"reference"),False)
    def test_tampered_source(self):
        p=packet("indiana",reference("indiana"),"reference")
        p["pdf_sha256"]="wrong"
        with self.assertRaises(ValueError):approve(p,True)
    def test_tampered_receipt(self):
        r=copy.deepcopy(self.receipt("kentucky"))
        r["approved_digest"]="wrong"
        with self.assertRaises(ValueError):scenario(r,self.inputs("kVA"))
    def test_indiana_billed_ratchet(self):
        i=self.inputs("kW"); i["prior_history"][0]=120000
        r=scenario(self.receipt("indiana"),i)
        self.assertEqual(r["billing_demand"],96000)
        self.assertEqual(r["assumed_demand_charge_usd"],960000)
    def test_kentucky_measured_ratchet(self):
        r=scenario(self.receipt("kentucky"),self.inputs("kVA"))
        self.assertEqual(r["billing_demand"],95000)
        self.assertEqual(r["assumed_demand_charge_usd"],950000)
    def test_missouri_grid_separate(self):
        r=scenario(self.receipt("missouri"),self.inputs("kW"))
        self.assertEqual(r["billing_demand"],80000)
        self.assertEqual(r["grid_demand_separate"],95000)
    def test_full_security_kept_separate(self):
        for case,unit,basis,expected in [("indiana","kW",1000000,24000000),
                                         ("kentucky","kVA",1000000,24000000),
                                         ("missouri","kW",24000000,24000000)]:
            original=scenario(self.receipt(case),self.inputs(unit))
            r=scenario(self.receipt(case),dict(self.inputs(unit),confirmed_full_security_basis_usd=basis))
            self.assertEqual(r["full_initial_collateral_usd"],expected)
            self.assertEqual(r["assumed_demand_charge_usd"],original["assumed_demand_charge_usd"])
    def test_bad_unit_and_history(self):
        for i in [self.inputs("kW"),dict(self.inputs("kVA"),prior_history=[]),
                  dict(self.inputs("kVA"),peak=float("nan")),dict(self.inputs("kVA"),confirmed_applicable=False)]:
            with self.assertRaises(ValueError):scenario(self.receipt("kentucky"),i)

if __name__=="__main__":unittest.main()
