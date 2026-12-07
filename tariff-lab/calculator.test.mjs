import assert from 'node:assert/strict';
import { evaluate, ohioFloor, vaFloor } from './calculator.mjs';
const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-6, a+' != '+b);
const va={tariff:'dominion',eligible_new_service:true,capacity:100000,term_months:168,decision_months:1,annual_discount_rate:0,net_investment:1100000,credit_relief_qualifies:false,assumed_unit_rates:{distribution:3,transmission:2,generation:10}};
const oh={tariff:'ohio',eligible_new_service:true,capacity:100000,term_months:96,decision_months:1,annual_discount_rate:0,net_investment:832000,credit_relief_qualifies:false,assumed_unit_rates:{demand:10,fixed:100},monthly_metered_kw:Array(96).fill(0),utility_confirmed_full_term_minimum_total:80000000};
const cases={
  '01 VA floor / hurdle flip':()=>{const v=evaluate(va);assert.deepEqual(v.monthly[0].floor,{distribution:85000,transmission:85000,generation:60000});near(v.break_even_investment_proxy,1025000);near(v.flat_break_even_investment_proxy,1275000);near(v.residual_investment_proxy,75000);assert.equal(v.recommendation_changes,true);},
  '02 VA full security at signing':()=>near(evaluate(va).initial_collateral_usd,150000000),
  '03 VA conditional relief and first annual release':()=>{const v=evaluate({...va,credit_relief_qualifies:true,decision_months:12});near(v.initial_collateral_usd,45000000);near(v.dominion_scheduled_collateral_balance_usd,41785714.28571429);near(v.break_even_investment_proxy,12300000);},
  '04 VA 40 MVA agreed first month / present value':()=>{assert.deepEqual(vaFloor(40000),{distribution:34000,transmission:34000,generation:24000});near(evaluate({...va,agreed_ramp_capacities:[40000],annual_discount_rate:.12}).break_even_investment_proxy,410000/(1.12**(1/12)));},
  '05 VA exit in year ten, no double-counting':()=>{const v=evaluate({...va,decision_months:168,exit_after_month:120});near(v.exit_charge_scenario.nominal,49200000);assert.equal(v.monthly.length,120);near(v.break_even_investment_proxy,172200000);},
  '06 Ohio first tier boundary and out-of-scope threshold':()=>{near(ohioFloor(25001,[]),15000.85);near(ohioFloor(75000,[]),57500);assert.throws(()=>ohioFloor(25000,[]),/25,000/);},
  '07 Ohio second tier / hurdle flip / posted security':()=>{const v=evaluate(oh);near(v.monthly[0].floor,82500);near(v.break_even_investment_proxy,825100);near(v.flat_break_even_investment_proxy,850100);near(v.initial_collateral_usd,40000000);assert.equal(v.recommendation_changes,true);},
  '08 Ohio tier cap at 120 MW':()=>near(ohioFloor(120000,[]),102000),
  '09 Ohio historical billing ratchet separate from cap':()=>{const meter=Array(96).fill(0);meter[0]=101000;const v=evaluate({...oh,monthly_metered_kw:meter,decision_months:2});near(v.monthly[1].floor,85850);near(v.break_even_investment_proxy,1683700);},
  '10 Ohio first ramp year and ambiguous coverage withheld':()=>{const v=evaluate({...oh,term_months:108,agreed_ramp_capacities:Array(12).fill(50000),monthly_metered_kw:Array(108).fill(0)});near(v.monthly[0].floor,42500);assert.throws(()=>evaluate({...oh,eligible_new_service:false}),/applicability/);},
  '11 Ohio contract fails to energize':()=>{const v=evaluate({...oh,net_investment:900000,credit_relief_qualifies:true,failed_to_energize:true,confirm_ohio_no_alternative_agreement:true,monthly_metered_kw:[]});near(v.monthly[0].floor,100000);near(v.break_even_investment_proxy,1000100);near(v.initial_collateral_usd,0);assert.equal(v.recommendation_changes,true);},
  '12 Ohio exit option eligibility and separate fee':()=>{const v=evaluate({...oh,decision_months:96,exit_after_month:60,utility_confirmed_exit_minimum_total:29703600});near(v.break_even_investment_proxy,79209600);assert.equal(v.monthly.length,60);assert.throws(()=>evaluate({...oh,decision_months:96,exit_after_month:59,utility_confirmed_exit_minimum_total:29703600}),/fifth post-ramp/);},
};
for (const [name,test] of Object.entries(cases)) {test();console.log('PASS '+name);}
console.log(Object.keys(cases).length+' worked scenarios passed');
