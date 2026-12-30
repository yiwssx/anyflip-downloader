# Documentation map

GitHub Issues are the sole source of work state and acceptance ([AnyFlip Issues](https://github.com/yiwssx/anyflip-downloader/issues), [portfolio normalization](https://github.com/yiwssx/rcat-deployment-control/issues/158)). This map routes enduring architecture, runbooks and verification rules; it is not a progress tracker. Prior accepted issues are unchanged.

| Domain | Canonical documentation |
| --- | --- |
| Processing, PDF output and source access | [PDF processing](PDF_PROCESSING.md) |
| Authentication, RBAC and API/data boundaries | [Identity and access](IDENTITY_AND_ACCESS.md), [Access operations](ACCESS_OPERATIONS.md) |
| Svelte design and compatibility | [Frontend design](FRONTEND_DESIGN.md) |
| Production host, quota and immutable release | [Host operations](HOST_OPERATIONS.md), [Web deployment compatibility](WEB_DEPLOYMENT.md) |
| Ingress and incident containment | [Ingress operations](INGRESS_OPERATIONS.md) |
| Signed staging and rollback | [Staging and rollback](STAGING_AND_ROLLBACK.md), [Release checklist](RELEASE_CHECKLIST.md) |
| Security and QA | [Quality and security](QUALITY_AND_SECURITY.md), [UIH acceptance](UIH_RELEASE_ACCEPTANCE.md), [GitHub repository policy](GITHUB_REPOSITORY_POLICY.md) |
| Development workflow | [Development workflow](DEVELOPMENT_WORKFLOW.md), [AGENTS.md](../AGENTS.md) |

The four compatibility file paths remain because scripts/workflows/tests consume them. Their dated guidance remains scoped to the original evidence and does not override the current quota owner, production authorization or accepted Issue closures.

## Immutable evidence and disposition of retired names

Every retired flat file below is reachable at the exact reviewed base commit. The canonical destination contains the enduring requirements, and obsolete operational commands are historical reference only.

| Retired source (immutable) | Destination | Disposition |
| --- | --- | --- |
| [P1_VERIFICATION](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/P1_VERIFICATION.md) | [PDF_PROCESSING](PDF_PROCESSING.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [UPSTREAM_RECONCILIATION_2026-11-15](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/UPSTREAM_RECONCILIATION_2026-11-15.md) | [PDF_PROCESSING](PDF_PROCESSING.md) | Historical procedure/decision; enduring requirements summarized, exact commands and evidence retained at origin |
| [AUTHENTICATION](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/AUTHENTICATION.md) | [IDENTITY_AND_ACCESS](IDENTITY_AND_ACCESS.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [RBAC_ARCHITECTURE](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/RBAC_ARCHITECTURE.md) | [IDENTITY_AND_ACCESS](IDENTITY_AND_ACCESS.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [RBAC_OPERATIONS](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/RBAC_OPERATIONS.md) | [ACCESS_OPERATIONS](ACCESS_OPERATIONS.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [GOOGLE_CUTOVER](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/GOOGLE_CUTOVER.md) | [ACCESS_OPERATIONS](ACCESS_OPERATIONS.md) | Historical procedure/decision; enduring requirements summarized, exact commands and evidence retained at origin |
| [FRONTEND_ARCHITECTURE](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/FRONTEND_ARCHITECTURE.md) | [FRONTEND_DESIGN](FRONTEND_DESIGN.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [CSS_ARCHITECTURE](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/CSS_ARCHITECTURE.md) | [FRONTEND_DESIGN](FRONTEND_DESIGN.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [ADMIN_FRONTEND_ARCHITECTURE](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/ADMIN_FRONTEND_ARCHITECTURE.md) | [FRONTEND_DESIGN](FRONTEND_DESIGN.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [SUI_SVELTE_DESIGN_SYSTEM](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/SUI_SVELTE_DESIGN_SYSTEM.md) | [FRONTEND_DESIGN](FRONTEND_DESIGN.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [SUI_SVELTE_BUILD_INTEGRATION](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/SUI_SVELTE_BUILD_INTEGRATION.md) | [FRONTEND_DESIGN](FRONTEND_DESIGN.md) | Historical procedure/decision; enduring requirements summarized, exact commands and evidence retained at origin |
| [SVELTE_ONLY_PRODUCTION_POLICY](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/SVELTE_ONLY_PRODUCTION_POLICY.md) | [FRONTEND_DESIGN](FRONTEND_DESIGN.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [ANYFLIP_QUOTA_SVELTE_PERMANENT_BOOT](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/ANYFLIP_QUOTA_SVELTE_PERMANENT_BOOT.md) | [HOST_OPERATIONS](HOST_OPERATIONS.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [SVELTE_ONLY_IMAGE_CONTROLLED_UPGRADE](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/SVELTE_ONLY_IMAGE_CONTROLLED_UPGRADE.md) | [HOST_OPERATIONS](HOST_OPERATIONS.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [SUI_SVELTE_REBOOT_PERSISTENCE](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/SUI_SVELTE_REBOOT_PERSISTENCE.md) | [HOST_OPERATIONS](HOST_OPERATIONS.md) | Historical procedure/decision; enduring requirements summarized, exact commands and evidence retained at origin |
| [SUI_SVELTE_PRODUCTION_CUTOVER](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/SUI_SVELTE_PRODUCTION_CUTOVER.md) | [HOST_OPERATIONS](HOST_OPERATIONS.md) | Historical procedure/decision; enduring requirements summarized, exact commands and evidence retained at origin |
| [UIH_DEPLOY_OPERATOR](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/UIH_DEPLOY_OPERATOR.md) | [HOST_OPERATIONS](HOST_OPERATIONS.md) | Historical procedure/decision; enduring requirements summarized, exact commands and evidence retained at origin |
| [HOST_ACCEPTANCE](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/HOST_ACCEPTANCE.md) | [HOST_OPERATIONS](HOST_OPERATIONS.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [DNS_O2O_INCIDENT](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/DNS_O2O_INCIDENT.md) | [INGRESS_OPERATIONS](INGRESS_OPERATIONS.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [CONTROLLED_TUNNEL_FALLBACK](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/CONTROLLED_TUNNEL_FALLBACK.md) | [INGRESS_OPERATIONS](INGRESS_OPERATIONS.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [STAGING_VERSIONED_ROLLBACK](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/STAGING_VERSIONED_ROLLBACK.md) | [STAGING_AND_ROLLBACK](STAGING_AND_ROLLBACK.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [UIH_FRONTEND_RISKS](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/UIH_FRONTEND_RISKS.md) | [QUALITY_AND_SECURITY](QUALITY_AND_SECURITY.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [GITHUB_SECURITY_ADMIN_RUNBOOK](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/GITHUB_SECURITY_ADMIN_RUNBOOK.md) | [QUALITY_AND_SECURITY](QUALITY_AND_SECURITY.md) | Technical contract/runbook consolidated, dated evidence scoped |
| [AGENT_SKILLS](https://github.com/yiwssx/anyflip-downloader/blob/a65ae16850abe86d176b49566e0e7f6ef89f960a/docs/AGENT_SKILLS.md) | [DEVELOPMENT_WORKFLOW](DEVELOPMENT_WORKFLOW.md) | Technical contract/runbook consolidated, dated evidence scoped |
