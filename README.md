# omsys

**Status: design stage.** There is no code to install yet. This repository currently holds the architecture and the decisions behind it.

omsys is an open-source orchestrator for engineering simulation: one problem description, one CLI and Python API, and many existing engines behind them.

You describe a problem once (geometry, mesh, physics, materials, boundary conditions, coupling, solver settings) in a YAML file validated by a published JSON Schema. omsys checks it against what each engine can do, translates it into that engine's own inputs, runs it, and returns results in neutral formats you can open in ParaView. Different physics can be coupled across different engines and methods (FEM, FVM, and later IGA) through preCICE.

omsys does not write its own numerical kernels. It builds on established open-source engines such as FEniCSx, MFEM, OpenFOAM, PETSc, preCICE and Gmsh.

The intended usage looks like this (not implemented yet):

```text
omsys check case.yaml            # validate, and list the backends that can run it
omsys run case.yaml --backend fenicsx
```

## Documentation

- [Architecture overview](docs/architecture.md)
- [Architecture decision records](docs/adr/)
- [Roadmap](docs/roadmap.md)
- [Rules for AI agents](AGENTS.md)

## License

The omsys core is licensed under the [Apache License 2.0](LICENSE). Backend adapters are separate packages under licenses compatible with the engines they drive. See [ADR 0003](docs/adr/0003-license-apache-2-and-dco.md).

Contributions are accepted under the [Developer Certificate of Origin](https://developercertificate.org/): sign off each commit with `git commit -s`.
