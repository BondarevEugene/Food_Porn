# OmniFactory commercial control

The mirrored `bot_commerce_contract.py` uses the existing trusted direct Fleet HMAC connection with a separate domain, version and receipt. It transmits only menu WayForPay policy (local/override/pause), local readiness, built-in amount and explicit opt-in. No keys, account identities, customer data or payment requests.

`OMNI_MANAGED_COMMERCE_ENABLED=false` by default. If enabled by the bot owner, only new live entitlement-bearing WayForPay menu invoices obey the fresh verified policy. Old compatible pending/approved invoices are returned unchanged; failed compatible invoices retry their stored amount. The PostgreSQL menu row serializes issuance, and checkout owner is checked. Test, donations and all other product/payment routes remain unchanged. Receipts are acknowledged before activating a policy in-process; stale/unverified configuration blocks new managed invoices instead of silently reverting to another price. Version 0 explicitly delegates to local pricing. Local opt-out is a separate owner action.

The public Telegram catalog displays a separate WayForPay note when opted in. The issued checkout uses its immutable stored amount. No merchant settings or existing prices are modified by installation. Enable only after a controlled integration pilot, not by merging.
