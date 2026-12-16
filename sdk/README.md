# Oikko verification SDKs

Generate from the versioned job API with the pinned OpenAPI Generator. Run the
controls from the repository root after `uv sync --locked`. The first generation
downloads the verified generator JAR from Maven Central. Java is required for
generation. Each consumer smoke also requires its language toolchain.

```sh
export PYTHON="$PWD/.venv/bin/python"
scripts/generate_sdks.sh node /tmp/oikko-node-sdk
sdk/smoke/run.sh node /tmp/oikko-node-sdk
```

Use the same commands with each language selector. The examples call the quota
endpoint, honor `Retry-After`, and retry the read once.

| Language | Selector | Smoke example | Release coordinate |
| --- | --- | --- | --- |
| Node | `node` | [node.cjs](smoke/node.cjs) | `@oikko/verification-sdk` |
| Python | `python` | [python.py](smoke/python.py) | `oikko-verification-sdk` |
| Go | `go` | [go.go](smoke/go.go) | `github.com/oikko/verification-sdk-go` |
| Java | `java` | [Smoke.java](smoke/Smoke.java) | `ai.oikko:oikko-verification-sdk` |
| .NET | `dotnet` | [Program.cs](smoke/Program.cs) | `Oikko.Verification` |

The coordinates are provisional until the release owner verifies namespace
ownership. GitHub Actions builds each candidate and exercises a clean install
against a loopback fixture. Publication is a separate release operation.

Assign a maintainer to review contract changes, regenerate packages, run all
five smoke jobs, and publish compatible versions. For breaking changes, keep
the existing versioned paths available for consumers during migration.
Use release credentials for an npm organization, a PyPI project, a tagged Go
module repository, a Maven Central namespace, and a NuGet package owner.
Configure registry permissions with your release account and supply publishing
identity through CI secret storage or trusted publishing where available.
