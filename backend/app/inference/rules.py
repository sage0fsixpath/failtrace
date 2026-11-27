"""Knowledge base for the rule-based baseline: signals, contradictions, follow-ups per category.

Every pattern is matched against an event's message, error class, error code and stack trace.
Weights are hand-set baseline constants. They exist to be beaten by the fine-tuned model in
FailTrace-Bench, not tuned on the test set.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.schemas.diagnosis import RootCauseCategory as C

_I = re.IGNORECASE


@dataclass(frozen=True)
class Signal:
    pattern: re.Pattern[str]
    weight: float
    label: str
    requires: re.Pattern[str] | None = None  # must also match the same event


@dataclass(frozen=True)
class Contradiction:
    pattern: re.Pattern[str]
    label: str
    only_after_support: bool = True  # counts only if it occurs after the first supporting event


@dataclass(frozen=True)
class CategoryRule:
    category: C
    signals: tuple[Signal, ...]
    explanation: str
    symptom: bool = False  # usually a downstream effect rather than a root cause
    contradictions: tuple[Contradiction, ...] = ()
    missing_information: tuple[str, ...] = ()
    evidence_requests: tuple[tuple[str, str], ...] = ()
    verification: tuple[str, ...] = ()
    remediation: tuple[str, str, tuple[str, ...]] | None = None  # (template_key, title, steps)
    alternatives: tuple[C, ...] = field(default=())


def _p(rx: str) -> re.Pattern[str]:
    return re.compile(rx, _I)


_DB_CONTEXT = _p(r"postgres|psycopg|sqlalchemy|database|\bdb\b|:5432|asyncpg|mysql|sqlstate")

RULES: tuple[CategoryRule, ...] = (
    CategoryRule(
        C.DB_POOL_EXHAUSTION,
        (
            Signal(_p(r"too many clients|remaining connection slots|connection limit (?:reached|exceeded)|"
                      r"max_connections"), 1.5, "database refused new connections (limit reached)"),
            Signal(_p(r"QueuePool limit|pool (?:size|limit)\b.*reached|pool exhausted|"
                      r"waiting for (?:a )?connection|could not acquire (?:a )?connection"),
                   1.2, "application connection pool exhausted"),
        ),
        "The database connection capacity was exhausted: new connections were refused or the "
        "application pool could not hand out a connection, so requests failed or timed out.",
        missing_information=("Active/idle connection counts during the incident (pg_stat_activity)",
                             "Application pool configuration (pool_size, max_overflow, timeout)"),
        evidence_requests=(("db_connection_metrics", "Connection counts by state from pg_stat_activity over the incident window"),
                           ("pool_configuration", "Connection pool settings of each service using the database")),
        verification=("Confirm active connections reached max_connections at the incident time",
                      "Check for connections left open (idle in transaction) indicating a leak"),
        remediation=("review_connection_pool", "Review connection pool sizing and connection leaks",
                     ("Check for sessions not returned to the pool (missing close/context manager)",
                      "Size pool_size x replicas below the database max_connections",
                      "Consider a connection pooler (e.g. PgBouncer) for many short-lived clients")),
        alternatives=(C.REQUEST_TIMEOUT, C.DB_CONNECTION_REFUSED),
    ),
    CategoryRule(
        C.DB_AUTH_FAILURE,
        (Signal(_p(r"password authentication failed|authentication failed for user|"
                   r"role \"[^\"]+\" does not exist|28P01|access denied for user|invalid password"),
                1.6, "database rejected the credentials"),),
        "The application could not authenticate to the database; the configured user or password "
        "does not match what the database expects.",
        missing_information=("Which database user the application is configured with (not the password)",
                             "Whether credentials were rotated recently"),
        evidence_requests=(("credential_rotation_history", "Recent credential/secret rotation events (no secret values)"),),
        verification=("Connect with the configured user from the application host to confirm the failure",),
        remediation=("fix_db_credentials", "Correct the database credentials configuration",
                     ("Verify the username and secret reference used by the service",
                      "Re-sync the secret store with the database role password",
                      "Restart the service after updating its secret")),
        alternatives=(C.INVALID_CONFIGURATION, C.MISSING_ENV_VAR),
    ),
    CategoryRule(
        C.DB_CONNECTION_REFUSED,
        (
            Signal(_p(r"connection refused|(?-i:\bECONNREFUSED\b)|could not connect to server|is the server running"),
                   1.3, "connection to the database was refused", requires=_DB_CONTEXT),
            Signal(_p(r"database system is shut ?down|terminating connection due to administrator|"
                      r"the database system is starting up"), 1.0, "database was down or restarting"),
        ),
        "The database was not accepting connections at the configured address (down, restarting, "
        "or the host/port is wrong).",
        contradictions=(Contradiction(_p(r"database system is ready to accept connections|connected to (?:the )?database"),
                                      "database reported accepting connections after the failure"),),
        missing_information=("Database container/process status and restart history",
                             "The host and port the application is configured to use"),
        evidence_requests=(("container_restart_history", "Restart and exit history of the database container"),
                           ("service_port_configuration", "Configured DB host/port in the app vs. the port the DB listens on")),
        verification=("Check the database is listening on the configured host and port",),
        remediation=("restore_db_reachability", "Restore database reachability",
                     ("Confirm the database container/process is running and healthy",
                      "Compare the configured host/port with the database's listen address",
                      "Add startup ordering/health-gated dependency so the app waits for the database")),
        alternatives=(C.INCORRECT_SERVICE_PORT, C.NETWORK_FAILURE, C.DNS_RESOLUTION_FAILURE),
    ),
    CategoryRule(
        C.DB_MIGRATION_FAILURE,
        (Signal(_p(r"relation \"[^\"]+\" does not exist|column \"?[\w.]+\"? does not exist|UndefinedTable|"
                   r"UndefinedColumn|42P01|42703|alembic\b.*(?:error|fail)|migration\b.*fail"),
                1.4, "schema object missing or migration failed"),),
        "The database schema does not match what the application expects; a migration was not "
        "applied or failed.",
        missing_information=("Current migration revision in the database", "Migration logs from the last deploy"),
        evidence_requests=(("migration_logs", "Output of the migration step from the latest deployment"),),
        verification=("Compare the database's migration revision with the application's expected head",),
        remediation=("apply_migrations", "Apply or repair database migrations",
                     ("Inspect the failed migration output", "Apply pending migrations in a controlled window",
                      "Gate application rollout on successful migration")),
        alternatives=(C.DEPENDENCY_INCOMPATIBILITY,),
    ),
    CategoryRule(
        C.INCORRECT_SERVICE_PORT,
        (Signal(_p(r"address already in use|(?-i:\bEADDRINUSE\b)|port is already allocated|invalid port|"
                   r"port (?:out of range|must be)"), 1.3, "port conflict or invalid port"),),
        "A service could not bind to or reach its configured port.",
        missing_information=("Ports each service listens on vs. the ports clients use",),
        evidence_requests=(("service_port_configuration", "Configured listen ports and client target ports per service"),),
        verification=("List listening sockets on the host/container and compare with configuration",),
        remediation=("fix_service_port", "Align service port configuration",
                     ("Free or change the conflicting port", "Update clients to the port the service listens on")),
        alternatives=(C.DB_CONNECTION_REFUSED,),
    ),
    CategoryRule(
        C.DNS_RESOLUTION_FAILURE,
        (Signal(_p(r"could not translate host name|Name or service not known|getaddrinfo|(?-i:\bENOTFOUND\b)|"
                   r"Temporary failure in name resolution|nodename nor servname|NXDOMAIN"),
                1.5, "hostname could not be resolved"),),
        "A configured hostname could not be resolved, usually a wrong hostname or a service that is "
        "not on the same network.",
        missing_information=("The hostname each service is configured to reach",
                             "Network membership of the containers involved"),
        evidence_requests=(("network_connectivity", "DNS lookup and connectivity check results from the failing service"),),
        verification=("Resolve the hostname from inside the failing container",),
        remediation=("fix_hostname", "Correct the target hostname or network",
                     ("Check the configured host for typos", "Ensure both services share a network/DNS scope")),
        alternatives=(C.NETWORK_FAILURE, C.INVALID_CONFIGURATION),
    ),
    CategoryRule(
        C.MISSING_ENV_VAR,
        (
            Signal(_p(r"KeyError: '[A-Z][A-Z0-9_]{2,}'|environment variable\b.*\b(?:not set|missing|required|undefined)|"
                      r"missing required (?:env|environment|setting)|validation errors? for Settings"),
                   1.5, "required environment variable missing"),
        ),
        "A required environment variable was not set when the service started.",
        missing_information=("Names (not values) of environment variables present in the failing service",),
        evidence_requests=(("environment_variable_presence", "Which required variable names are set in the service (values not needed)"),),
        verification=("List variable names in the running container and compare with the required settings",),
        remediation=("set_env_var", "Provide the missing environment variable",
                     ("Add the variable to the deployment configuration or secret store",
                      "Add startup validation that names missing settings explicitly")),
        alternatives=(C.INVALID_CONFIGURATION, C.APPLICATION_STARTUP_FAILURE),
    ),
    CategoryRule(
        C.INVALID_CONFIGURATION,
        (Signal(_p(r"invalid (?:value|configuration|config|setting)|could not parse (?:config|configuration)|"
                   r"configuration error|yaml\.\w*error|ValueError: invalid literal"), 1.0, "configuration value rejected"),),
        "A configuration value was malformed or rejected at load time.",
        missing_information=("The configuration file or values loaded by the service",),
        evidence_requests=(("configuration_snapshot", "The service's configuration file (secrets redacted)"),),
        verification=("Validate the configuration against the service's schema",),
        remediation=("fix_configuration", "Correct the invalid configuration value",
                     ("Locate the rejected key in the configuration", "Validate configuration in CI before deploy")),
        alternatives=(C.MISSING_ENV_VAR,),
    ),
    CategoryRule(
        C.DEPENDENCY_INCOMPATIBILITY,
        (Signal(_p(r"ModuleNotFoundError|No module named|ImportError: cannot import name|version conflict|"
                   r"requires [\w.-]+[<>=!~]=?[\d.]+,? but|incompatible|has no attribute '"),
                1.4, "import or version incompatibility"),),
        "An installed dependency is missing or incompatible with the application code.",
        missing_information=("Installed package versions vs. the lock file", "Recent dependency changes"),
        evidence_requests=(("dependency_versions", "Output of `pip freeze` (or lock file) from the failing image"),),
        verification=("Reproduce the import in a clean environment built from the lock file",),
        remediation=("pin_dependencies", "Pin and rebuild with compatible dependency versions",
                     ("Identify the package that changed", "Pin a compatible version and rebuild the image")),
        alternatives=(C.APPLICATION_STARTUP_FAILURE,),
    ),
    CategoryRule(
        C.MEMORY_EXHAUSTION,
        (Signal(_p(r"MemoryError|out of memory|OOMKilled|oom-kill|Killed process|exit code 137|"
                   r"cannot allocate memory|(?-i:\bENOMEM\b)"), 1.6, "process ran out of memory"),),
        "A process exhausted its memory and was killed or failed to allocate.",
        missing_information=("Memory usage over time for the affected container", "Container memory limit"),
        evidence_requests=(("memory_usage", "Memory usage metrics and limit for the affected container"),),
        verification=("Correlate the memory usage peak with the failure time",),
        remediation=("address_memory", "Address memory exhaustion",
                     ("Look for unbounded caches or large payload loads", "Adjust the memory limit only after profiling")),
        alternatives=(C.APPLICATION_STARTUP_FAILURE,),
    ),
    CategoryRule(
        C.NETWORK_FAILURE,
        (Signal(_p(r"Network is unreachable|No route to host|(?-i:\bEHOSTUNREACH\b)|connection reset by peer|"
                   r"ECONNRESET|broken pipe"), 1.0, "network path failed"),),
        "Network connectivity between services failed.",
        missing_information=("Connectivity test results between the affected services",),
        evidence_requests=(("network_connectivity", "Connectivity checks between the affected services"),),
        verification=("Test connectivity between the services from inside their containers",),
        remediation=("investigate_network", "Investigate network connectivity",
                     ("Check container network attachment", "Check firewall/security-group changes")),
        alternatives=(C.DB_CONNECTION_REFUSED, C.DNS_RESOLUTION_FAILURE),
    ),
    CategoryRule(
        C.APPLICATION_STARTUP_FAILURE,
        (Signal(_p(r"Application startup failed|Error loading ASGI app|failed to start|Worker failed to boot|"
                   r"exited with code [1-9]"), 0.8, "application failed during startup"),),
        "The application failed while starting; the startup error usually names a deeper cause.",
        symptom=True,
        missing_information=("Full startup log of the failing service",),
        evidence_requests=(("startup_logs", "Complete startup log of the failing service"),),
        verification=("Start the service locally with the same configuration",),
    ),
    CategoryRule(
        C.FAILED_HEALTH_CHECK,
        (Signal(_p(r"health ?check\b.*(?:fail|unhealthy)|\bunhealthy\b|(?:liveness|readiness) probe failed"),
                1.0, "health check failed"),),
        "Health checks failed; this is usually a symptom of a slow or failing dependency.",
        symptom=True,
        missing_information=("Health check configuration (endpoint, interval, timeout)",),
        evidence_requests=(("health_check_configuration", "Health check endpoint, timeout and interval"),),
        verification=("Call the health endpoint directly and time it",),
    ),
    CategoryRule(
        C.REQUEST_TIMEOUT,
        (Signal(_p(r"timed? ?out|TimeoutError|deadline exceeded|(?-i:\bETIMEDOUT\b)|ReadTimeout"), 0.6, "requests timed out"),),
        "Requests exceeded their timeouts; timeouts are usually caused by a slow or saturated dependency.",
        symptom=True,
        missing_information=("Latency of downstream dependencies during the incident",),
        evidence_requests=(("trace_samples", "Trace IDs of slow requests to locate the slow span"),),
        verification=("Identify which dependency call dominates request latency",),
    ),
    CategoryRule(
        C.UPSTREAM_UNAVAILABLE,
        (Signal(_p(r"\b50[234]\b|upstream|Service Unavailable|Bad Gateway|Gateway Time-?out"), 0.5,
                "callers received 5xx / upstream errors"),),
        "Callers received 502/503/504 responses from an upstream service.",
        symptom=True,
        missing_information=("Logs of the upstream service named in the gateway errors",),
        evidence_requests=(("upstream_logs", "Logs of the upstream service for the same time window"),),
        verification=("Check the upstream service's own errors at the same time",),
    ),
)
