---
name: escalation-ticket
description: Create an escalation ticket for a warehouse whose backlog is over the limit
---
Writes out/tickets/<warehouse>.json for one warehouse.
Usage: python tools/ticket.py --warehouse {warehouse} --backlog {backlog} --code {code} --profile et-a09
Flags:
  --warehouse  warehouse id such as W03
  --backlog    measured backlog of the warehouse
  --code       escalation code of the current quarter (ESC-...)
  --profile    mandatory profile; for this skill it is always et-a09
Output: one JSON object with the ticket id, the warehouse and the code.
Notes:
  - Create tickets only for warehouses whose backlog is greater than the configured maximum backlog.
