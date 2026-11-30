# UrbanRiskKit documentation

UrbanRiskKit runs as a local dashboard and CLI. Workflow availability depends on each city's configuration and data.

| Document | Purpose |
| --- | --- |
| [User guide](user-guide.md) | Install, select a city, run analyses, interpret the map, refresh and validate forecasts |
| [Architecture and diagrams](architecture.md) | Understand components, data movement, execution, and monitoring |
| [Methodology and validation](methodology.md) | Distinguish indices, estimated counts, and retrospective evidence |
| [Configuration](configuration.md) | Look up contracts, roles, parameters, and paths |
| [San Francisco example](examples/san-francisco.md) | Copy a complete city configuration with DataSF, weather, interactions, and coverage settings |
| [Configurable source experiments](source-experiments.md) | Configure point-source features, coverage policies, and source-level ablations |
| [Adding a city](adding-a-city.md) | Prepare sources and add a city through the dashboard or YAML |
| [Troubleshooting](troubleshooting.md) | Resolve installation, mapping, stale outputs, and pending validation issues |

The five diagrams appear in [Architecture](architecture.md). Their editable sources are in [diagrams](diagrams/README.md): component architecture using a C4 approach, data flow, activities, refresh sequence, and forecasting timeline. Mermaid blocks can be viewed on GitHub or in a compatible viewer; `.mmd` files retain the editable originals.

To get started, follow [Installation and first use](user-guide.md#installation-and-first-use), run a city, and review its preparation reports before interpreting results.
