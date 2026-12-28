"""Version-controlled permission catalogue and built-in roles (data, not runtime user/role assignments).

Source: python-migration-plan/04-rbac-security.md sections 2.3 and 2.4. Changing this file does NOT change
an already-applied migration; add a new migration for catalogue changes.
"""

SYSTEM = "system"
PROJECT = "project"

# (code, scope, category, description)
PERMISSIONS: list[tuple[str, str, str, str]] = [
    ("user:read", SYSTEM, "user", "View users"),
    ("user:approve", SYSTEM, "user", "Approve pending users"),
    ("user:reject", SYSTEM, "user", "Reject pending users"),
    ("user:disable", SYSTEM, "user", "Disable users"),
    ("user:enable", SYSTEM, "user", "Re-enable users"),
    ("system_admin:grant", SYSTEM, "user", "Grant or revoke the system administrator role"),
    ("role:read", SYSTEM, "role", "View roles"),
    ("role:manage", SYSTEM, "role", "Create, edit and delete roles"),
    ("role:assign_privileged", SYSTEM, "role", "Assign roles containing permissions the assigner lacks"),
    ("permission:read", SYSTEM, "role", "View the permission catalogue"),
    ("llm_configuration:read", SYSTEM, "llm", "View LLM configurations"),
    ("llm_configuration:manage", SYSTEM, "llm", "Manage LLM configurations"),
    ("reference_data:manage", SYSTEM, "reference", "Manage tenants and domains"),
    ("audit_log:read", SYSTEM, "audit", "Read audit logs"),
    ("project:create", SYSTEM, "project", "Create projects"),
    ("skill:read", SYSTEM, "skill", "Read the global skill library"),
    ("skill:manage", SYSTEM, "skill", "Create and edit global skills"),
    ("skill:review", SYSTEM, "skill", "Review skill versions"),
    ("project:read", PROJECT, "project", "Read the project"),
    ("project:update", PROJECT, "project", "Update the project"),
    ("project:delete", PROJECT, "project", "Delete the project"),
    ("member:read", PROJECT, "member", "View project members"),
    ("member:manage", PROJECT, "member", "Add, update and remove members"),
    ("role:assign", PROJECT, "role", "Assign project roles to members"),
    ("agent:read", PROJECT, "agent", "View agents"),
    ("agent:create", PROJECT, "agent", "Create agents"),
    ("agent:update", PROJECT, "agent", "Update agents"),
    ("agent:delete", PROJECT, "agent", "Delete agents"),
    ("tool:read", PROJECT, "tool", "View tools"),
    ("tool:create", PROJECT, "tool", "Create tools"),
    ("tool:update", PROJECT, "tool", "Update tools"),
    ("tool:delete", PROJECT, "tool", "Delete tools"),
    ("tool:execute", PROJECT, "tool", "Execute tools on behalf of a run"),
    ("secret:use", PROJECT, "secret", "Attach secret references to tools"),
    ("workflow:read", PROJECT, "workflow", "View workflows"),
    ("workflow:create", PROJECT, "workflow", "Create workflows"),
    ("workflow:update", PROJECT, "workflow", "Update workflows"),
    ("workflow:delete", PROJECT, "workflow", "Delete workflows"),
    ("workflow:publish", PROJECT, "workflow", "Publish, pause and activate workflows"),
    ("workflow:execute", PROJECT, "workflow", "Execute workflows"),
    ("run:read", PROJECT, "run", "View runs, events and usage"),
    ("run:create", PROJECT, "run", "Start runs"),
    ("run:cancel", PROJECT, "run", "Cancel own runs"),
    ("run:cancel_any", PROJECT, "run", "Cancel any run in the project"),
    ("run:resume", PROJECT, "run", "Resume runs"),
    ("run:approve", PROJECT, "run", "Approve or reject tool calls"),
    ("run:provide_input", PROJECT, "run", "Answer agent input requests"),
    ("run:read_sensitive", PROJECT, "run", "Read unredacted tool input/output"),
    ("artifact:read", PROJECT, "artifact", "Read artifacts"),
    ("artifact:write", PROJECT, "artifact", "Upload artifacts"),
    ("api_key:manage", PROJECT, "api_key", "Manage project API keys"),
]

_sys = [c for c, s, *_ in PERMISSIONS if s == SYSTEM]
_prj = [c for c, s, *_ in PERMISSIONS if s == PROJECT]

# (name, scope, description, permission codes)
BUILT_IN_ROLES: list[tuple[str, str, str, list[str]]] = [
    ("system_admin", SYSTEM, "Platform administrator", _sys),
    (
        "user_admin",
        SYSTEM,
        "Manages user lifecycle",
        [c for c in _sys if c.startswith("user:")] + ["role:read", "permission:read"],
    ),
    ("platform_auditor", SYSTEM, "Read-only audit access", ["audit_log:read", "user:read", "role:read"]),
    ("project_admin", PROJECT, "Full control inside one project", [c for c in _prj if c != "project:create"]),
    (
        "project_builder",
        PROJECT,
        "Builds agents, tools and workflows and runs them",
        [
            "project:read",
            "member:read",
            "agent:read",
            "agent:create",
            "agent:update",
            "agent:delete",
            "tool:read",
            "tool:create",
            "tool:update",
            "tool:delete",
            "tool:execute",
            "workflow:read",
            "workflow:create",
            "workflow:update",
            "workflow:delete",
            "workflow:publish",
            "workflow:execute",
            "run:read",
            "run:create",
            "run:cancel",
            "run:resume",
            "run:approve",
            "run:provide_input",
            "artifact:read",
            "artifact:write",
        ],
    ),
    (
        "project_operator",
        PROJECT,
        "Operates runs",
        [
            "project:read",
            "member:read",
            "agent:read",
            "tool:read",
            "workflow:read",
            "run:read",
            "run:create",
            "run:cancel",
            "run:resume",
            "run:approve",
            "run:provide_input",
            "artifact:read",
            "artifact:write",
        ],
    ),
    ("project_approver", PROJECT, "Approves runs", ["project:read", "run:read", "run:approve", "run:provide_input"]),
    ("project_viewer", PROJECT, "Read-only", [c for c in _prj if c.endswith(":read")]),
]
# NOTE: plan role `system_support` (system role granting project:read/run:read in any project) is NOT seeded:
# it contradicts the rule role_scope == permission_scope. See DECISION_REGISTER N-12.


# ---- Additions after the initial seed (each applied by its own migration; 0001 must keep seeding the baseline only) ----
ADDITIONS_0003: list[tuple[str, str, str, str]] = [
    ("secret:manage", PROJECT, "secret", "Create and delete project secret references"),
]
ROLE_ADDITIONS_0003: dict[str, list[str]] = {"project_admin": ["secret:manage"]}
ALL_PERMISSIONS = PERMISSIONS + ADDITIONS_0003
# Removed by 0007 (manual skill review dropped: every skill version is reviewed automatically). 0001 still seeds them.
REMOVALS_0007: list[str] = ["skill:review"]
