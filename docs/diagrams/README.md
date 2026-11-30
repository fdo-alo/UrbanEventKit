# Diagram sources

| Mermaid file | Contents |
| --- | --- |
| [architecture.mmd](architecture.mmd) | Application components, source editor, and coverage policies |
| [data-flow.mmd](data-flow.mmd) | Data sources, forecast outputs, and monthly coverage and evaluation |
| [workflow.mmd](workflow.mmd) | Execution planning, publication, and failure handling |
| [refresh-sequence.mmd](refresh-sequence.mmd) | Monitor, JobManager, worker, and refresh |
| [forecasting-timeline.mmd](forecasting-timeline.mmd) | Temporal example, mature labels, and validation |

The diagrams are also included as Mermaid blocks in [architecture.md](../architecture.md), where GitHub can render them. They use common Mermaid syntax to support editing and SVG export in a compatible viewer. UrbanRiskKit does not require an external diagram service at runtime.

When changing an `.mmd` file, update its corresponding block in `architecture.md`. Timeline dates are illustrative, not results from an actual run.
