"""Organization roles. Stored values are fixed by the database check constraint.

owner = business owner, admin = finance manager, accountant, staff = employee,
auditor = read-only reviewer.
"""

OWNER = "owner"
ADMIN = "admin"
ACCOUNTANT = "accountant"
STAFF = "staff"
AUDITOR = "auditor"

ALL_ROLES = (OWNER, ADMIN, ACCOUNTANT, STAFF, AUDITOR)
READ = ALL_ROLES
WRITE = (OWNER, ADMIN, ACCOUNTANT, STAFF)
FINANCE = (OWNER, ADMIN, ACCOUNTANT)
MANAGE = (OWNER, ADMIN)
AUDIT_READ = (OWNER, ADMIN, AUDITOR)
