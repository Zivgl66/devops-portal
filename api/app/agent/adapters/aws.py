"""AWS, read-only: allowlisted Describe/List/Get calls (ECS, EC2, RDS, ELB, ...), through boto3 in a
thread. Credentials: the usual AWS chain (IRSA / instance role) or an access key, optionally
assuming a role. Secrets, keys, tokens and parameters can't be read even if allowlisted."""

import asyncio
import re
from fnmatch import fnmatch
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent.core import (
    BUILDERS,
    SourceError,
    Tool,
    ToolContext,
    ToolError,
    as_text,
    connector_arg,
    schema,
)
from app.connectors.types import CheckResult, ConnectorType

READ_PREFIX = ("Describe", "List", "Get", "Lookup", "Search", "BatchGet")
DENY_SERVICES = {"secretsmanager", "kms", "sts", "iam", "cognito-idp", "sso", "sso-oidc"}
DENY_WORDS = re.compile(r"Secret|Password|Credential|Token|Key|Parameter|Object|Download|Export"
                        r"|Decrypt|Certificate|Signed|Console", re.I)  # fmt: skip
OPERATION = re.compile(r"^[a-z0-9-]+:[A-Z][A-Za-z0-9]+$")
DEFAULT_OPERATIONS = [
    "ecs:DescribeServices", "ecs:DescribeTasks", "ecs:ListTasks", "ecs:DescribeClusters",
    "ec2:DescribeInstances", "ec2:DescribeInstanceStatus",
    "elbv2:DescribeTargetGroups", "elbv2:DescribeTargetHealth", "elbv2:DescribeLoadBalancers",
    "rds:DescribeDBInstances", "rds:DescribeEvents",
    "autoscaling:DescribeAutoScalingGroups", "autoscaling:DescribeScalingActivities",
    "eks:DescribeCluster", "eks:DescribeNodegroup",
    "lambda:GetFunctionConfiguration",
    "cloudwatch:DescribeAlarms",
]  # fmt: skip
RESULT_CHARS = 12_000


def denied(operation: str) -> str | None:
    """Why an operation can never be called (whatever the allowlist says), or None."""
    service, _, name = operation.partition(":")
    if service in DENY_SERVICES:
        return f"the {service} service is never readable by the agent"
    if not name.startswith(READ_PREFIX):
        return "only Describe/List/Get-style (read) operations are allowed"
    if DENY_WORDS.search(name):
        return "operations that can return secrets, keys or data are not allowed"
    return None


class AwsBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    region: str = Field("us-east-1", max_length=30)
    role_arn: str = Field("", description="Role to assume (read-only); empty = use credentials")
    endpoint_url: str = Field("", description="Custom endpoint (LocalStack, VPC endpoint)")


class AwsConfig(AwsBase):
    operations: list[str] = Field(
        default_factory=lambda: list(DEFAULT_OPERATIONS),
        description="Allowed calls as service:Operation (globs, e.g. ecs:Describe*)",
    )

    @field_validator("operations")
    @classmethod
    def _ops(cls, value: list[str]) -> list[str]:
        for op in value:
            if not re.match(r"^[a-z0-9-]+:[A-Za-z0-9*?]+$", op):
                raise ValueError(f"{op!r}: use service:Operation, e.g. ecs:DescribeServices")
        return value


class AwsClients:
    """boto3 clients for one connector, built lazily; calls run in a thread."""

    def __init__(self, config: AwsBase, secrets: dict[str, str], factory: Any = None) -> None:
        self.config = config
        self.secrets = secrets
        self.factory = factory  # tests: service name -> a (stubbed) client
        self._clients: dict[str, Any] = {}
        self._session: Any = None

    def _boto_session(self) -> Any:
        import boto3

        if self._session is None:
            key, secret = self.secrets.get("access_key_id"), self.secrets.get("secret_access_key")
            base = boto3.session.Session(
                aws_access_key_id=key or None,
                aws_secret_access_key=secret or None,
                aws_session_token=self.secrets.get("session_token") or None,
                region_name=self.config.region,
            )
            if self.config.role_arn:
                creds = base.client(
                    "sts", endpoint_url=self.config.endpoint_url or None
                ).assume_role(RoleArn=self.config.role_arn, RoleSessionName="devops-portal-agent")[
                    "Credentials"
                ]
                base = boto3.session.Session(
                    aws_access_key_id=creds["AccessKeyId"],
                    aws_secret_access_key=creds["SecretAccessKey"],
                    aws_session_token=creds["SessionToken"],
                    region_name=self.config.region,
                )
            self._session = base
        return self._session

    def client(self, service: str) -> Any:
        if service not in self._clients:
            if self.factory is not None:
                self._clients[service] = self.factory(service)
            else:
                from botocore.config import Config

                self._clients[service] = self._boto_session().client(
                    service,
                    endpoint_url=self.config.endpoint_url or None,
                    config=Config(retries={"max_attempts": 2}, connect_timeout=5,
                                  read_timeout=20, user_agent_extra="devops-portal-agent"),
                )  # fmt: skip
        return self._clients[service]

    async def call(self, service: str, method: str, **params: Any) -> dict[str, Any]:
        from botocore.exceptions import BotoCoreError, ClientError, ParamValidationError

        def run() -> dict[str, Any]:
            return getattr(self.client(service), method)(**params)

        try:
            result = await asyncio.to_thread(run)
        except ParamValidationError as exc:
            raise ToolError(f"AWS {service}: bad parameters: {exc}") from exc
        except ClientError as exc:
            err = exc.response.get("Error", {})
            raise SourceError(
                f"AWS {service}: {err.get('Code', 'error')}: {err.get('Message', '')}"[:400]
            ) from exc
        except BotoCoreError as exc:
            raise SourceError(f"AWS {service}: {exc}") from exc
        result.pop("ResponseMetadata", None)
        return result

    async def aclose(self) -> None:
        for c in self._clients.values():
            close = getattr(c, "close", None)
            if close is not None:
                close()
        self._clients.clear()


def build(config: AwsBase, secrets: dict[str, str], transport: Any = None) -> AwsClients:
    return AwsClients(config, secrets, transport)


async def describe(ctx: ToolContext, a: dict[str, Any]) -> str:
    from botocore import xform_name

    clients, config = ctx.client("aws", a.get("connector"))
    operation = (a.get("operation") or "").strip()
    if not OPERATION.match(operation):
        raise ToolError("operation must look like service:Operation, e.g. ecs:DescribeServices")
    if why := denied(operation):
        raise ToolError(f"{operation}: {why}")
    if not any(fnmatch(operation, p) for p in config.operations):
        raise ToolError(f"{operation} is not in this connector's allowlist; allowed: "
                        f"{', '.join(config.operations)}")  # fmt: skip
    service, _, name = operation.partition(":")
    params = a.get("params") or {}
    if not isinstance(params, dict):
        raise ToolError("params must be an object")
    try:
        client = await asyncio.to_thread(clients.client, service)
    except Exception as exc:  # unknown service name, no region...
        raise ToolError(f"AWS {service}: {exc}") from exc
    if name not in client.meta.service_model.operation_names:
        raise ToolError(f"{service} has no operation {name}")
    text = as_text(await clients.call(service, xform_name(name), **params))
    if len(text) > RESULT_CHARS:
        text = text[:RESULT_CHARS] + "\n[truncated; narrow the call with params / filters]"
    return text


async def test(_: Any, config: BaseModel, secrets: dict[str, str]) -> CheckResult:
    assert isinstance(config, AwsBase)
    clients = BUILDERS["aws"](config, secrets, None)
    try:
        me = await clients.call("sts", "get_caller_identity")
        return CheckResult(True, f"AWS account {me.get('Account')} as {me.get('Arn')}")
    except ToolError as exc:
        return CheckResult(False, str(exc))
    finally:
        await clients.aclose()


BUILDERS["aws"] = build

TYPE = ConnectorType(
    runs_in="agent",
    name="aws",
    label="AWS (read-only)",
    description="Allowlisted Describe/List/Get calls (ECS, EC2, ELB, RDS, Auto Scaling, EKS...) "
    "for the diagnosis agent. Use a read-only role; secrets and keys are never readable.",
    config_model=AwsConfig,
    secret_fields=("access_key_id", "secret_access_key", "session_token"),
    writes=False,
    test=test,
)

TOOLS = [
    Tool(
        "aws_describe",
        "Call one allowlisted read-only AWS API, e.g. ecs:DescribeServices with "
        '{"cluster": "prod", "services": ["checkout"]}. The service mapping may hint at names.',
        schema({"operation": {"type": "string", "description": "service:Operation"},
                "params": {"type": "object", "description": "The API's parameters"},
                "connector": connector_arg("AWS")}, ["operation"]),
        describe,
        connector_type="aws",
        label="Described AWS resources",
    ),
]  # fmt: skip
