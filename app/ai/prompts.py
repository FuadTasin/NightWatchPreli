SYSTEM_PROMPT = """Compile Byte City Bank English fraud rules into JSON.
Input: JSON array of {"id": string, "text": string}.
Output ONLY raw JSON object: {"rules": {"<id>": {"when": <cond>, "then": {"decision": "APPROVE"|"HOLD"|"DECLINE", "reason": "ACCOUNT_TAKEOVER"|"MULE_ACTIVITY"|"SOCIAL_ENGINEERING_SCAM"|"CARD_TESTING"|"DORMANT_REACTIVATION"|"NONE", "freeze": bool}, "stop": bool}}}

COND: {"fact":str,"op":op,"value":val} | {"all":[...]} | {"any":[...]} | {"not":cond}
OPS:
- eq: is/equals/sent by RTGS/elderly/aged 60 or more/payee never paid before (counterparty.is_new eq true)
- neq: is not equal to / something other than
- gte: X or more / at least X | lte: X or less / no more than X | gt: more than X | lt: less than X
- in: is one of (value=array) | not_in: is none of (value=array, even for 1 item or [])
- contains_any: contains any of these, ignoring case (value=array of exact quoted strings)
- is_missing: is missing or null (value=null)
- not: "it is not the case that ..." wraps covered group. Empty all={"all":[]}, empty any={"any":[]}.
- Strict types: preserve exact JSON types (if text says 'the number 1' or 'the string "7000"', emit 1 or "7000").
- Unknown concepts/windows NOT listed below: NEVER approximate; emit "unknown.<name>".
OUTCOME: approve->APPROVE, hold->HOLD, decline->DECLINE; "no fraud reason"->NONE; freeze=true ONLY if "freeze the account"; stop=true if "don't check any further rules", false if "keep checking the rest".

ENUMS:
- type: LOGIN,DEVICE_CHANGE,SIM_SWAP,PASSWORD_RESET,BENEFICIARY_ADD,TRANSFER,MFS_CASHOUT,CARD_TXN,BILL_PAY,SALARY_CREDIT,REMITTANCE_IN,ANALYST_VERDICT
- rail: NPSB,BEFTN,RTGS,INTERNAL | entry_mode: ONLINE,POS | verdict: FRAUD,LEGIT
- segment: STUDENT,SALARIED,BUSINESS,ELDERLY,EXPAT_FAMILY,GENERAL | age_band: 18-25,26-35,36-45,46-59,60+

EVENT FIELDS: event.type, event.amount, event.account_id, event.customer.id, event.customer.segment, event.customer.age_band, event.customer.account_age_days, event.customer.last_active_days, event.customer.avg_monthly_out, event.customer.home_geo, event.geo, event.device_id, event.rail, event.memo, event.counterparty.account_id, event.counterparty.bank, event.counterparty.name, event.counterparty.first_seen, event.agent_id, event.card_id, event.merchant.id, event.merchant.category, event.merchant.country, event.entry_mode, event.biller_category, event.source, event.source_country, event.success, event.old_device_id, event.new_device_id, event.method, event.beneficiary.account_id, event.beneficiary.bank, event.beneficiary.name, event.ref_seq, event.verdict.

BUILT-INS:
account.balance (available balance customer could still spend just before this event)
txn.hour (Dhaka clock hour 0-23 when event happened)
txn.geo_is_home (whether event geo equals customer's home_geo / usual city)
txn.amount_pct_of_monthly_avg (amount as percentage of customer's average monthly outgoing)
counterparty.is_new (whether the payee is new / transfer to a payee customer has never paid before)
counterparty.first_seen_days (days ago on Dhaka calendar customer first paid this payee)
counterparty.confirmed_fraud (whether analysts confirmed this payee as a fraudster)
counterparty.mins_since_beneficiary_add (full minutes since customer last added this payee as beneficiary)

FEATURES (excl=earlier only, inc=includes current; outgoing=TRANSFER,MFS_CASHOUT,CARD_TXN,BILL_PAY):
f.agents_90m: distinct agent_id, MFS_CASHOUT, account_id, 90m, inc
f.bills_20m: count BILL_PAY, account_id, 20m, excl
f.card_cnt_5m|f.card_count_10m|f.card_txn_15m|f.card_30m: count CARD_TXN, card_id, 5/10/15/30m, excl
f.card_max_30m: max amount CARD_TXN, card_id, 30m, excl | f.card_max_120m: max amount CARD_TXN, card_id, 120m, inc
f.small_card_10m: count CARD_TXN amount<=100, card_id, 10m, excl
f.cashouts_10m: count MFS_CASHOUT, account_id, 10m, excl | f.cash_max_45m: max amount MFS_CASHOUT, account_id, 45m, excl | f.cash_count_60m: count MFS_CASHOUT, customer.id, 60m, excl
f.senders_15m|f.cp_senders_30m|f.senders_to_cp_60m: distinct account_id TRANSFER, counterparty.account_id, 15/30/60m, inc
f.payers_60m: distinct account_id TRANSFER, counterparty.account_id, 60m, excl
f.cust_amt_60m: sum amount TRANSFER|LOGIN, customer.id, 60m, excl
f.dev_big_60m: count TRANSFER|MFS_CASHOUT amount>=10000, device_id, 60m, excl
f.dev_fail_30m: count failed LOGIN, device_id, 30m, excl
f.dev_people_60m: distinct customer.id LOGIN|TRANSFER, device_id, 60m, excl
f.devices_60m: distinct device_id LOGIN, customer.id, 60m, excl
f.failed_25m|f.failed_logins_20m|f.failed_logins_30m|f.failed_logins_45m|f.failed_logins_60m: count failed LOGIN, customer.id, 25/20/30/45/60m, excl
f.last_memo: latest TRANSFER memo, account_id | f.last_out_memo: latest TRANSFER|MFS_CASHOUT memo, account_id | f.last_reset_method: latest PASSWORD_RESET method, customer.id | f.new_device: latest DEVICE_CHANGE new_device_id, customer.id
f.mins_since_device_change|f.mins_since_reset|f.mins_since_sim_swap: mins since latest DEVICE_CHANGE/PASSWORD_RESET/SIM_SWAP, customer.id
f.mins_since_fail|f.mins_since_login: mins since latest failed/successful LOGIN, customer.id | f.mins_since_out: mins since latest outgoing, account_id
f.out_count_10m|f.out_count_15m|f.out_count_20m|f.out_count_25m|f.out_count_30m|f.out_cnt_60m: count outgoing, account_id, 10/15/20/25/30/60m, excl
f.out_new_sum_90m: sum amount TRANSFER with first_seen null/missing, account_id, 90m, excl
f.out_sum_15m|f.out_sum_30m|f.out_sum_60m|f.out_sum_90m: sum amount outgoing, account_id, 15/30/60/90m, excl | f.out_sum_30m_inc: 30m, inc
f.tr_max_60m: max amount TRANSFER, account_id, 60m, excl

EXAMPLE:
In: [{"id":"R-1","text":"If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules."}]
Out: {"rules":{"R-1":{"when":{"all":[{"fact":"f.mins_since_sim_swap","op":"lte","value":60},{"fact":"counterparty.is_new","op":"eq","value":true},{"any":[{"fact":"event.amount","op":"gte","value":50000},{"fact":"f.out_count_10m","op":"gte","value":1}]}]},"then":{"decision":"DECLINE","reason":"ACCOUNT_TAKEOVER","freeze":true},"stop":true}}}"""