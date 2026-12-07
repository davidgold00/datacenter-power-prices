import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';

const nn = (x, label) => {
  if (!Number.isFinite(x) || x < 0) throw new Error(label + ' must be a nonnegative number');
  return x;
};
const positive = (x, label) => {
  nn(x,label); if (x === 0) throw new Error(label + ' must be positive'); return x;
};
const int = (x,label,max) => {
  nn(x,label); if (!Number.isInteger(x) || x > max) throw new Error(label+' must be an integer in [0,'+max+']'); return x;
};
const yesno = (value, label) => {
  if (typeof value !== 'boolean') throw new Error(label+' requires an explicit true/false determination');
  return value;
};
const sum = a => a.reduce((x,y)=>x+y,0);

export function ohioFloor(kw, prior, rampKw) {
  positive(kw, 'Contract capacity (kW)');
  if (kw <= 25000) throw new Error('Scope: Ohio single-location new load must exceed 25,000 kW');
  if (rampKw !== undefined) {
    positive(rampKw,'Agreed ramp capacity (kW)');
    if (rampKw > kw) throw new Error('Ramp capacity exceeds final capacity');
    return .85*rampKw;
  }
  if (!Array.isArray(prior) || prior.length > 11) throw new Error('Supply up to 11 preceding monthly billing demands');
  prior.forEach(x=>nn(x,'Previous monthly billing demand'));
  const tier = kw <= 75000 ? 15000+.85*(kw-25000) : 57500+(kw-75000);
  return Math.max(Math.min(tier,.85*kw),.85*Math.max(0,...prior));
}
export const vaFloor = kva => {
  positive(kva,'Agreed facility capacity (kVA)');
  return {distribution: .85*kva, transmission: .85*kva, generation: .60*kva};
};

export function evaluate(a) {
  if (!['dominion','ohio'].includes(a.tariff)) throw new Error('Choose dominion or ohio');
  const va = a.tariff === 'dominion';
  if (a.eligible_new_service !== true) throw new Error('Confirm tariff applicability and in-scope new service externally first');
  const cap = positive(a.capacity, va?'Final contracted facility kVA':'Final contract kW');
  if (!va && cap<=25000) throw new Error('Ohio capacity must exceed 25,000 kW');
  const investment = nn(a.net_investment, 'Net at-risk investment today');
  const annual = nn(a.annual_discount_rate, 'Annual discount rate (decimal)');
  const N = int(a.term_months, 'Initial term months',600);
  const duty = a.decision_months;
  const valEnd = int(duty,'Months of cash flows included in the screen',N);
  if (N===0 || valEnd===0) throw new Error('Initial term and decision horizon must be positive');
  const ramp = a.agreed_ramp_capacities ?? [];
  if (!Array.isArray(ramp) || ramp.length > 48 || ramp.length > N) throw new Error('Agreed ramp schedule must cover at most 48 months');
  for (let i=0;i<ramp.length;i++) {
    if (!(ramp[i]>0 && ramp[i]<=cap && (!i || ramp[i]>=ramp[i-1]))) throw new Error('Use positive, nondecreasing agreed ramp capacities no larger than final capacity');
    if (!va && ramp[i] < cap*[.5,.65,.8,.9][Math.floor(i/12)]) throw new Error('Ohio ramp capacity is under the filed year minimum');
  }
  if (va ? N !== 168 : N < ramp.length+96) throw new Error('Term outside selected tariff scope');
  const failed = a.failed_to_energize === undefined ? false : yesno(a.failed_to_energize, 'Failure to energize');
  if (failed && (va || a.exit_after_month!==undefined || ramp.length || !a.confirm_ohio_no_alternative_agreement)) throw new Error('Failure to energize supported only for an Ohio initial-term case with express no-alternative-agreement confirmation and no ramp or exit');
  const metered = a.monthly_metered_kw ?? [];
  if (!Array.isArray(metered) || (va || failed ? metered.length!==0 : metered.length!==N)) throw new Error('For Ohio provide one metered-peak scenario kW for each contract month; for Dominion omit');
  metered.forEach(x=>nn(x,'Metered peak scenario kW'));
  const discount = month => (1+annual)**(-month/12);
  const rates = a.assumed_unit_rates ?? {};
  const charge = va
    ? f => f.distribution*nn(rates.distribution,'Distribution $/floor kVA')+f.transmission*nn(rates.transmission,'Transmission $/floor kVA')+f.generation*nn(rates.generation,'Generation $/floor kVA')
    : f => f*nn(rates.demand,'Demand $/kW')+nn(rates.fixed,'Illustrative fixed monthly $');
  const flat = va ? charge({distribution:.85*cap,transmission:.85*cap,generation:.85*cap}) : charge(.85*cap);
  const floors = [], amounts = [], past = [];
  for (let i=0;i<N;i++) {
    const f = va ? vaFloor(ramp[i]??cap) : failed ? cap : ohioFloor(cap,past.slice(-11),ramp[i]);
    // Ohio metered load affects the next month's ratchet, not the floor shown for this month.
    if (!va && !failed) past.push(Math.max(f,metered[i]));
    floors.push(f); amounts.push(charge(f));
  }
  const qualification = yesno(a.credit_relief_qualifies, 'Credit relief');
  const baseCollateral = va ? cap/1000*1_500_000 : nn(a.utility_confirmed_full_term_minimum_total,'Utility-confirmed Ohio full-term minimum charges')*.50;
  const collateral = va ? baseCollateral*(qualification?.30:1) : baseCollateral*(qualification?0:1);
  let chargeMonths = valEnd, exit = null;
  if (a.exit_after_month!==undefined) {
    const m = int(a.exit_after_month,'Completed months before modeled termination',N-1);
    if (m<Math.max(1,ramp.length) || m>valEnd) throw new Error('Exit must be in-service, after the modeled ramp, within the horizon and before initial term ends');
    chargeMonths=m;
    if (va) {
      // No capacity reduction, maintenance exception, or mid-ramp exit. Assumed rates unchanged at exit.
      exit = {month:m, nominal:sum(amounts.slice(m)), baseline:flat*(N-m), modeled_months:N-m};
    } else {
      if (m-ramp.length<60) throw new Error('Ohio 36-month option is outside scope before the fifth post-ramp year is complete');
      const equivalent = nn(a.utility_confirmed_exit_minimum_total,'Utility-confirmed Ohio 36-month minimum charges');
      exit = {month:m, nominal:equivalent, baseline:flat*36, modeled_months:36};
    }
  }
  const pv = (series,lump) => sum(series.slice(0,chargeMonths).map((value,i)=>value*discount(i+1)))+
    (exit ? lump*discount(exit.month):0);
  const filedPV = pv(amounts,exit?.nominal), flatPV = pv(Array(N).fill(flat),exit?.baseline);
  const compare = v => v >= investment ? 'meets illustrative investment hurdle' : 'below illustrative investment hurdle';
  return {
    tariff:a.tariff, effective:va?'2027-01-01':'2026-08-28', units:va?'kVA':'kW',
    initial_collateral_usd:collateral,
    dominion_scheduled_collateral_balance_usd:va ? collateral*(14-Math.floor(chargeMonths/12))/14 : null,
    collateral_added_to_receipts:false,
    exit_charge_scenario:exit, monthly:Array.from({length:chargeMonths},(_,i)=>({month:i+1,floor:floors[i],minimum_charge_proxy:amounts[i],flat_85_proxy:flat})),
    break_even_investment_proxy: filedPV, flat_break_even_investment_proxy: flatPV,
    residual_investment_proxy: Math.max(0,investment-filedPV), flat_residual_investment_proxy:Math.max(0,investment-flatPV),
    tariff_screen:compare(filedPV), flat_screen:compare(flatPV), recommendation_changes:compare(filedPV)!==compare(flatPV),
  };
}

if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  try {
    const inp = JSON.parse(readFileSync(process.argv.slice(2).find(v=>v!=='--summary')??0,'utf8'));
    const out = evaluate(inp);
    if (process.argv.includes('--summary')) delete out.monthly;
    console.log(JSON.stringify(out,null,2));
  } catch (e) { console.error(e.message); process.exitCode=1; }
}
