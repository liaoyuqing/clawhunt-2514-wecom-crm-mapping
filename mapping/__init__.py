"""WeCom external contact to CRM contact mapping draft (design deliverable).

Modules
-------
rules        three-level matching rules, pure functions
status       match_status state machine and its illegal transitions
cases        the machine-readable set of 20 fabricated mapping cases
doccheck     AC1 / AC3 assertions read straight out of the markdown documents
ddl_verify   executes docs/ddl/wecom_external_contact.sql on a real PostgreSQL 16
"""

__all__ = ["rules", "status", "cases", "doccheck", "ddl_verify"]