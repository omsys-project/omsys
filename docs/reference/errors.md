# Error codes

<!-- Generated from the error-code registry; do not edit. See ADR 0050. -->

Every problem omsys reports has one of these stable codes, a JSON pointer to the
offending value and, where it can, the accepted alternatives and a fix. Programs
act on the code and those fields, never on the message text. `omsys errors --json`
returns this list.

| Code | Severity | Meaning | Fix |
|---|---|---|---|
| `assumption.above_lowest_temperature` | warning | The temperature goes below the lowest the material's properties are given for. | Use properties for the temperatures of the result. |
| `assumption.below_highest_temperature` | warning | The temperature goes above the highest the material's properties are given for. | Use properties for the temperatures of the result. |
| `assumption.below_yield` | warning | The von Mises stress is above the material's yield strength, where it is not elastic. | Read the stresses above the yield strength as a sign of yielding, not as values. A stress that grows as the mesh gets finer is that of a sharp corner. |
| `assumption.small_density_change` | warning | The density changes too much with the temperature for the Boussinesq approximation, which counts the change in the fluid's weight only. | Check the temperatures, `reference_temperature` and `volumetric_expansion`. If they are right, the flow needs a compressible model, which omsys does not have yet. |
| `assumption.small_displacement` | warning | The body moves far enough for its change of shape to matter, which the model leaves out. | Check the loads, their units and the stiffness. If they are right, the problem needs a model with large displacements, which omsys does not have yet. |
| `assumption.small_plastic_strain` | warning | The plastic strain is larger than the small strains the model takes. | Check the loads and their units. Where the body does yield that far, the result leaves out how its shape changes the forces. |
| `assumption.small_strain` | warning | The strain is larger than the small strains the model takes. | Check the loads, their units and the stiffness. A strain that grows as the mesh gets finer is that of a sharp corner or a point support, not of the body. |
| `backend.boundary_not_in_mesh` | error | A boundary condition's region has no facets in the mesh the engine read. | Check the region's selector and the mesh; the condition would have no effect. |
| `backend.cannot_run` | error | The backend cannot run the case, for the reasons the other issues give; `alternatives` lists the installed backends that can. | Choose a backend from `alternatives`, or change the case. |
| `backend.checkpoint_mismatch` | error | The checkpoint a run was to start from belongs to another mesh or another problem. | Continue a run with the case it had, or run the case from its start. |
| `backend.conflicting_supports` | error | Where two boundaries meet, one is a plane of symmetry and the other is moved through it. | Prescribe a displacement that stays in the plane. |
| `backend.contract_mismatch` | error | The backend implements a different version of the backend contract. | Install a version of the backend built for this version of omsys. |
| `backend.field_not_on_mesh` | error | A field of another physics block has no value at a node of this block's mesh. | Report this with the case: both blocks are meshed the same way. |
| `backend.net_boundary_flow` | error | The velocities prescribed let more flow into the domain than out of it, or less, which no incompressible flow can. | Change the velocities so that as much flows in as out. |
| `backend.non_finite_value` | error | A value the solver used or computed is not a finite number, so there is no result. | Check the expressions the case gives, such as a square root or a logarithm of a negative number, where they are evaluated. |
| `backend.not_well_posed` | error | The problem as written has no unique solution, so it cannot be solved. | Add the condition the issue names. |
| `backend.outside_table` | error | The temperature of the solution leaves the range a material property's table covers. | Add rows that cover it, or check the case: nothing is taken beyond the table's ends. |
| `backend.precice_missing` | error | A coupled case needs preCICE where the backend's engine runs, and it is not there. | Install it as the issue says. |
| `backend.run_failed` | error | The engine exited with an error. | Read the engine log named in the issue. |
| `backend.setting_not_used` | warning | A solver setting does not apply to this problem and is not used. | Remove the setting. |
| `backend.solver_failed` | error | The engine's solver stopped without converging. | Raise the solver's iteration limit or, where the backend has one, use the direct linear solver. |
| `backend.start_conflict` | error | The initial displacement of a body does not meet a condition on its displacement. | Start from a displacement the condition holds at, or let the condition grow from it. |
| `backend.step_too_short` | error | The time step would have to be shorter than the shortest allowed to meet the tolerance. | Raise `tolerance`, lower `min_step`, or remove a jump from the conditions. |
| `backend.stress_smoothed` | warning | The stress is written with one value at each node. It jumps where two materials meet, so the values at the nodes there are averages of both sides. | Read the stress a few elements away from the interface, or use finer elements there. The displacement is not affected. |
| `backend.symmetry_not_flat` | error | A boundary with a `symmetry` condition does not lie in one plane. | Give each plane a region and a condition of its own. |
| `backend.timed_out` | error | The run passed its wall-time limit and was stopped. | Coarsen the mesh, lengthen the time step, or ask for a longer wall time. |
| `backend.unsupported_analysis` | error | The backend cannot run this physics steady or transient, as the case asks. | Choose another backend. |
| `backend.unsupported_boundary_condition` | error | The backend does not support this boundary condition type for this physics. | Use a supported type (see `alternatives`) or another backend. |
| `backend.unsupported_character` | error | The backend cannot solve a problem of this mathematical character, such as a nonlinear or a hyperbolic one. | Choose another backend. |
| `backend.unsupported_coupling` | error | The backend cannot take part in a coupled run. | Run each physics block as a case of its own, or choose a backend that can. |
| `backend.unsupported_domains` | error | The case solves a physics on several domains, and the backend takes one. | Choose another backend, or solve on one domain with one material. |
| `backend.unsupported_feature` | error | The backend does not solve an optional part of this physics that the case uses, such as thermal expansion. | Choose another backend, or leave that part out of the case. |
| `backend.unsupported_kind` | error | The backend does not solve this kind of problem. | Choose a backend that lists the kind among its `kinds` in `omsys backends`. |
| `backend.unsupported_mesh_format` | error | The backend cannot read the mesh in the format it was written in. | Choose a mesh format the backend lists, or another backend. |
| `backend.unsupported_physics` | error | The backend cannot solve this physics. | Choose a backend that lists this physics in `omsys backends`. |
| `backend.unsupported_platform` | error | The backend does not run on this platform (operating system and processor). | Run on a platform the backend lists (see `alternatives`), or choose another backend. |
| `backend.unsupported_property` | error | The backend does not take a material property that depends on the position or on the temperature, as the case gives it. | Choose another backend, or give a constant. |
| `backend.unsupported_resources` | error | The backend cannot use the requested resources (several MPI ranks or a GPU). | Request one rank or no GPU, or choose another backend. |
| `backend.unsupported_time_stepping` | error | The case chooses output times, adaptive steps or checkpoints, and the backend has none. | Remove the setting, or use a backend that offers it. |
| `check.balance_failed` | error | What flows into the body does not add up: the result does not satisfy its equations. | Check the convergence of the run and the loads and conditions of the case, and in a flow the time step. If they are right, the backend's result is wrong: report it with the run directory. |
| `check.depends_on_tolerance` | error | The states of a dynamic system change too much when its tolerance does, so their values cannot be trusted. | Lower `solver.tolerance` or end the run earlier. In a system where a small change of the start grows without end, no tolerance gives the states late in the run. |
| `check.not_checked` | warning | A check after the solve could not be made; the reason says why. | Nothing is known to be wrong with the result. Read the reason: a coarse mesh is to be refined, and results that could not be read need the verify extra. |
| `check.not_converged` | error | A linear solve did not converge, or its true residual is too large to trust. | Use the direct solver, a stronger preconditioner, a tighter tolerance or more iterations; check that the case fixes the body so the system is not singular. |
| `cli.backend_required` | error | More than one backend is installed and none was named. | Pass --backend with a name `omsys backends` lists. |
| `cli.backend_unavailable` | warning | A backend or the mesher is installed but its environment could not be started; an error when the command needed it. | Install its environment, for example `pixi install -e <name>`. |
| `cli.file_exists` | error | A file the command would write is there already. | Name another folder, or move the file. |
| `cli.file_not_found` | error | The case or benchmark file does not exist or cannot be read. | Give the path of a case or benchmark file. |
| `cli.invalid_backend` | error | The backends named for the physics blocks of the case are not written as they must be. | Write BLOCK=BACKEND for each physics block, separated by commas. |
| `cli.invalid_wall_time` | error | The wall time asked for is not a positive time. | Give a time with a unit, e.g. "2 h"; a plain number is seconds. |
| `cli.mcp_unavailable` | error | The MCP server needs the mcp package, which is not installed. | Install omsys with its mcp extra: pip install 'omsys[mcp]'. |
| `cli.unexpected_error` | error | The command stopped on an error omsys did not expect. | Report it as a fault in omsys, with the command line. |
| `cli.unknown_backend` | error | No installed backend has this name. | Use a name `omsys backends` lists. |
| `cli.unknown_example` | error | No case with this name ships with omsys. | Use a name `omsys examples` lists. |
| `cli.unknown_physics` | error | The physics catalog has no entry with this name. | Use a name `omsys catalog` lists. |
| `cli.unknown_schema` | error | There is no published schema with this name. | Use one of the names in `alternatives`. |
| `cli.unknown_schema_part` | error | The schema describes nothing at this JSON pointer. | Use one of the pointers in `alternatives`, or leave `at` out for the whole schema. |
| `cli.usage` | error | The command line is not valid. | Run `omsys <command> --help`. |
| `compare.backends_required` | error | A comparison needs two backends or more, each named once. | Name two installed backends or more, each once; `omsys backends` lists them. |
| `config.invalid_toml` | error | The omsys configuration file is not valid TOML. | Fix the syntax; the message gives the line. |
| `config.invalid_value` | error | A setting in the omsys configuration file has an invalid value. | Give a value of the kind in `expected`. |
| `config.unknown_key` | error | The omsys configuration file has a setting omsys does not know. | Remove it, or correct its name (see `alternatives`). |
| `coupling.closed_flow` | error | A flow beside a solid has no boundary with a `pressure` condition, so neither the level of its pressure nor the room for the solid to move is known. | Give the flow an open boundary, with a `pressure` condition. |
| `coupling.condition_on_interface` | error | A block has a boundary condition of its own where the coupling already gives it one. | Remove it. A coupling of heat stands for a temperature, heat flux or convection; one of a flow and a solid for any condition. |
| `coupling.invalid_exchange` | error | The fields exchanged do not fit the coupling's strength. | Exchange one field for `one_way`, and two, one from each block, for `two_way` and `strong`. |
| `coupling.not_monolithic` | error | The coupling asks for one system for both blocks, which its strength or its physics does not allow. | Use `strength: strong` with two `heat_transfer` blocks, or `strategy: partitioned`. |
| `coupling.required` | error | The case has two physics blocks and does not say how they act on each other. | Add a `coupling` section, or run each block as a case of its own. |
| `coupling.same_region` | error | The two coupled blocks are on the same region, so they share no interface. | Give each block a region of its own. |
| `coupling.setting_not_used` | error | An advanced setting of a coupling would have no effect with its strategy, its strength or its acceleration. | Remove the setting, or make the change `fix` names. |
| `coupling.several_domains` | error | A physics block of a coupled run is solved on several domains. | Give each coupled block one domain with one material. |
| `coupling.time_required` | error | A coupled case has no `solver.time`; a coupled run steps through time. | Add `solver.time`. A steady state is where a long enough run ends. |
| `coupling.unknown_physics` | error | A coupling names a physics block that is not there, or not one it couples. | Use a name from `alternatives`. |
| `coupling.unsupported_field` | error | A coupled block's physics does not have the field exchanged. | Exchange a field both blocks' catalog entries list as a coupling field. |
| `expression.syntax_error` | error | An expression is not a valid formula. | Fix the formula at the column given; see the expression grammar in the schema. |
| `expression.temperature_without_unit` | error | A material property's formula uses the temperature T and does not say in which unit. | Add `temperature_unit`, such as degC or K: the unit T has in the formula. |
| `expression.time_in_steady_run` | error | An expression uses the time t in a steady run. | Add `solver.time` for a transient run, or remove t from the formula. |
| `expression.too_complex` | error | An expression is too long or nested too deeply. | Simplify the formula. |
| `expression.unknown_function` | error | An expression calls a function omsys does not provide. | Use one of the functions in `alternatives`. |
| `expression.unknown_name` | error | An expression uses a name that is not x, y, z, t or pi. In a material property, T takes the place of t. | Use one of the names in `alternatives`; quantities cannot be referenced by name. |
| `fenicsx.option_not_allowed` | error | A PETSc option is not one the FEniCSx backend passes through, or its value is not a plain word or number. | Use an option from the allowed list; options that write files or load code are never passed (ADR 0028). |
| `fenicsx.unknown_option` | error | `solver.backend_options.fenicsx` holds an option the FEniCSx backend does not have. | Use `petsc_options`, a mapping of PETSc option names to values. |
| `file.alias_not_allowed` | error | The file uses a YAML alias (`*name`); case files may not, since aliases can expand without bound. | Write the value out in full. |
| `file.duplicate_key` | error | A key appears twice in the same mapping; YAML would silently keep only the last. | Remove or rename one of the two keys. |
| `file.invalid_yaml` | error | The file is not valid YAML or JSON. | Fix the syntax at the line given. |
| `file.non_finite_number` | error | A number is NaN or infinite. | Give a finite number. |
| `file.non_string_key` | error | A key is not text: YAML reads `on`, `yes`, `no` and numbers as booleans or numbers. | Quote the key, e.g. `'on':`, or rename it. |
| `file.not_a_mapping` | error | The file does not hold a mapping of keys to values at the top level. | Start the file with `schema: omsys/v0.1`. |
| `job.already_ended` | warning | The job to cancel had already ended, so nothing was stopped. | Read its outcome with `omsys status`. |
| `job.invalid_request` | error | A job command was given a value it cannot use. | Give a value of the kind in `expected`. |
| `job.not_started` | error | The process of a job ended, or did nothing, before the job began. | Report it as a fault in omsys, with the message. |
| `job.still_stopping` | warning | The job was asked to stop and is still stopping its engines. | Ask for its status again. |
| `job.unknown` | error | There is no job with this name. | Use a name `omsys status` lists. |
| `job.unknown_command` | error | Only a command that solves can be started as a job. | Start `run`, `verify`, `study`, `sweep`, `uncertainty` or `optimise`; the other commands answer at once, and `compare` cannot be a job. |
| `job.unknown_log` | error | The job has no log with this name. | Use one of the names in `alternatives`. |
| `limits.disk_exceeded` | error | The run wrote more to disk than the user's limit allows, and was stopped. | Make the case smaller, or raise `disk` under [limits] in the configuration. |
| `limits.ranks_exceeded` | error | The case asks for more MPI ranks than the user's limits allow. | Lower `resources.ranks`, or raise `ranks` under [limits] in the configuration. |
| `limits.too_many_jobs` | error | As many runs as the user's limit allows are already going. | Wait for a run to finish, or raise `jobs` under [limits] in the configuration. |
| `limits.wall_time_exceeded` | error | The wall time asked for is above the user's limit. | Ask for less, or raise `wall_time` under [limits] in the configuration. |
| `material.file_not_found` | error | A material's `$ref` names a file that does not exist or cannot be read. | Give the path of a material file, relative to the case file. |
| `material.invalid_file` | error | A material file is not valid YAML or JSON, is not a map of properties, or holds a `$ref` or placeholder of its own. Its properties are checked as an inline material's are, and those issues point at the case's `$ref`. | Fix the material file at the place the message names. |
| `material.invalid_table` | error | The temperatures of a property's table do not increase from row to row. | Order the rows from the lowest temperature to the highest, each once. |
| `material.missing_property` | error | A material lacks a property its physics needs. | Add the property named in `expected` to the material. |
| `material.out_of_range` | error | A material property is outside the range its physics allows, such as a Poisson's ratio of 0.5 or more. | Correct the value; the allowed range is in `expected`. |
| `material.unknown_property` | error | No physics using the material knows this property; often a typo. | Remove the property or correct its spelling (see `alternatives`). |
| `material.unsupported_variation` | error | A material property depends on the position or the temperature, which the physics that uses it does not take for this property. | Give a constant, or what the physics catalog lists for the property. |
| `material.unused` | error | A material is not used by any physics, so its properties cannot be checked. | Use it in a physics block or remove it. |
| `mesh.blocks_do_not_fit` | error | In a monolithic coupling, the two blocks touch elsewhere than on the interface, or a block has a condition on a boundary of the other. | Name the whole boundary the blocks share as the `interface`, and give each condition in the block whose boundary it is on. |
| `mesh.boundary_of_other_domain` | error | In a coupled case, a boundary condition or the interface is on a boundary that is not one of the block's own region. | Name a boundary of the block's region; the interface must be one of both blocks'. |
| `mesh.condition_inside_the_body` | error | A flux, convection, traction or pressure is given on a boundary that has the body on both sides, where there is no outside for it to come from. | Give it on a boundary that is on the outside only. A source inside the body is the `source` or `body_force`. |
| `mesh.domain_without_physics` | error | A named part of the geometry has no physics. The engines would keep its cells in the mesh with nothing to solve there, and report values that mean nothing. | Give it a material in the physics's `materials`, or leave it out on purpose with the mesh's `leave_out`. |
| `mesh.domains_not_joined` | error | The domains of one physics share no boundary, so their meshes would not join and nothing would pass from one to the other. | Join the parts in the geometry, so that they share the face between them: `Coherence;` or BooleanFragments in a `.geo` file, or an imprint in the CAD program. |
| `mesh.empty_selection` | error | A region's box or plane selects nothing in the geometry. | Check the coordinates against the geometry. |
| `mesh.empty_shape` | error | A built-in shape has no extent: `max` is not greater than `min` in every direction, or a radius or length is 0. Or nothing is left of the shapes combined. | Correct the coordinates. |
| `mesh.file_has_fields` | error | The case refines the mesh near regions, and its .geo file sets sizes with fields. | Give the sizes in one place: the file's fields, or `mesh.refine`. |
| `mesh.file_not_found` | error | A geometry or mesh file named in the case does not exist. | Give the path relative to the case file. |
| `mesh.inverted_elements` | error | The mesh has elements that are flat or folded over, where no solution has a meaning. | Use a smaller mesh size where the geometry is thin or curved, or `order: 1`. |
| `mesh.no_domain` | error | The geometry has no surface or volume to mesh. | Check that the geometry file holds a 2D or 3D body. |
| `mesh.not_refined` | error | The mesh near a region is much coarser than `mesh.refine` asks for. | Remove what fixes the number of elements there in the .geo file, such as Transfinite. |
| `mesh.overlapping_regions` | error | Two regions share part of the geometry but not all of it, so the mesh cannot say which of them a facet or cell belongs to. | Use regions that are the same or share nothing. |
| `mesh.part_without_effect` | error | A part of a combined shape changes nothing. | Correct its coordinates, or remove it. |
| `mesh.poor_elements` | warning | Some elements of the mesh are badly shaped; gradients such as stress are less accurate there. | Use a smaller mesh size near thin parts, or remove tiny edges from the geometry. |
| `mesh.unknown_tag` | error | A region names entity tags the geometry does not have. | Use tags from `alternatives`; the Gmsh GUI shows them. |
| `mfem.preconditioner_not_available` | error | The case asks for a preconditioner PyMFEM's serial build does not have. | Use `jacobi`, `ilu` or `none`, or another backend. |
| `mfem.unknown_option` | error | `solver.backend_options.mfem` is given, but the MFEM backend has no options. | Remove it. |
| `mfem.unsupported_element` | error | The mesh has elements other than triangles and tetrahedra, or of order 3 or more, which the MFEM backend does not solve on. | Mesh with triangles or tetrahedra of order 1 or 2. |
| `model.boundary_without_condition` | error | A physics that needs a condition on every boundary has a boundary without one. | Give each boundary a condition; a wall at rest is a `velocity` of 0 m/s. |
| `model.component_out_of_plane` | error | A vector has a z component, but the mesh is two-dimensional. | Remove the `z` component. |
| `model.conflicting_conditions` | error | Two boundary conditions fix the same quantity on the same boundary, so one of them would have no effect. | Keep one of them, or put them on boundaries that share nothing. |
| `model.conflicting_solver_settings` | error | Solver settings contradict each other, e.g. a preconditioner for a direct solver. | Remove one of the two settings. |
| `model.domain_left_out` | error | A domain is listed in `leave_out`, and a physics is solved on it. | Remove it from `leave_out`, or from the physics. |
| `model.geometry_not_allowed` | error | `geometry` is given together with an existing mesh file. | Remove `geometry`, or generate the mesh with `mesh: {generator: gmsh, size: ...}`. |
| `model.geometry_required` | error | A generated mesh needs a `geometry` to mesh. | Add `geometry`, or give an existing mesh with `mesh: {file: ...}`. |
| `model.invalid_output_time` | error | An output time or a checkpoint is outside the run, out of order, or not at the end of a time step. | Give times within the run that the steps reach, or let the steps adapt. |
| `model.invalid_time_range` | error | The end time is not after the start time. | Make `solver.time.end` greater than `solver.time.start`. |
| `model.invalid_time_step` | error | The time step is not positive or is longer than the whole run. | Give a step between 0 and `end - start`. |
| `model.missing_parameter` | error | A physics block lacks a parameter the run needs, e.g. an initial value for a transient run. | Add the parameter named in `expected`. |
| `model.not_portable` | warning | The case uses backend options, which other backends ignore or read differently. | Keep them if the case is meant for that backend only; otherwise use the common `solver` settings. |
| `model.parts_do_not_combine` | error | The parts of a combined shape do not fit together: the first one is not added, two have the same name, or some are in 2D and others in 3D. | Begin with a part to `add`, name each part once, and use shapes of one dimension. |
| `model.plane_not_allowed` | error | `plane` is given, but the mesh is three-dimensional. | Remove `plane`. |
| `model.plane_required` | error | A two-dimensional mesh needs `plane`: plane stress or plane strain. | Add `plane: stress` for a thin plate loaded in its plane, `plane: strain` for a long body. |
| `model.region_and_materials` | error | A physics gives `materials`, which names each domain and its material, and also `region` or `material`. | Keep `materials` for several domains, or `region` and `material` for one. |
| `model.scheme_needs_equal_steps` | error | The time scheme needs steps of one length, and the case lets them adapt. | Use `implicit_euler` or `crank_nicolson` with `solver.time.adaptive`. |
| `model.scheme_not_available` | error | The physics cannot be solved with the time scheme the case asks for. | Use one of the schemes the issue lists, or leave `scheme` out. |
| `model.template_parameter` | error | The parameters of a geometry template do not make the part it describes. | Give sizes within the limits the issue states. |
| `model.unsupported_analysis` | error | The case asks for a transient run of a physics that has only a steady form, or the other way round. | Remove `solver.time` for a steady run, or choose a physics with a transient form. |
| `model.unused_parameter` | error | A parameter has no effect without another one, which the physics block does not give. | Add the other parameter, or remove this one. |
| `openfoam.boundary_inside` | error | A condition is prescribed on facets inside the domain. | Prescribe it on the boundary of the domain. |
| `openfoam.container_failed` | error | The container ended before OpenFOAM solved anything. | Read the engine log; Docker may not share the run's folder. |
| `openfoam.docker_unavailable` | error | OpenFOAM runs in a container, and Docker is not installed or does not answer. | Install and start Docker, or name its command in `OMSYS_DOCKER`. |
| `openfoam.image_missing` | error | The OpenFOAM container image is not on this machine; a run never downloads it. | Run the `docker pull` command the message gives. |
| `openfoam.outside_xy_plane` | error | The geometry is a surface that does not lie flat in the x-y plane. | Draw it in the x-y plane. |
| `openfoam.port_unavailable` | error | In a coupled run, the port on which the other solver reaches OpenFOAM is taken. | Run it again: another port is chosen. |
| `openfoam.setting_not_available` | error | The case gives a solver setting that OpenFOAM's segregated solver cannot apply. | Remove it, or use `solver.nonlinear` as the message says. |
| `openfoam.time_dependent_condition` | error | A condition on the boundary of a flow depends on time, which the OpenFOAM backend cannot apply. | Give a value without `t`. |
| `openfoam.two_dimensions_only` | error | The case is three-dimensional, and the OpenFOAM backend solves a flow coupled to a solid in 2D only. | Pose the flow in a plane. |
| `openfoam.uniform_flow` | error | The velocity prescribed does not vary, and OpenFOAM's residuals cannot tell when such a flow has converged. | Prescribe a velocity that varies, such as 0 on a wall. |
| `openfoam.unknown_option` | error | `solver.backend_options.openfoam` is given, but the backend has no options. | Remove it. |
| `openfoam.unsupported_element` | error | The mesh has elements other than triangles and quadrilaterals, or in 3D tetrahedra, of order 1. | Mesh with elements of order 1, and in 3D with tetrahedra. |
| `optimise.infeasible` | error | No point that was solved meets every constraint. | Look at the points in the result: widen the limits, or ease a constraint. |
| `optimise.invalid_request` | error | An optimisation needs limits for each parameter and one objective, and its constraints must be readable. | Give limits as `size=5 mm, 20 mm`, `minimise` or `maximise` a quantity such as `max temperature` or a parameter's name, and write a constraint as `max von_mises_stress <= 100 MPa`. |
| `optimise.not_converged` | error | The search made its most runs before it ended. The best point so far is in the result. | Allow more `runs`, vary fewer parameters, or accept a larger `tolerance`. |
| `optimise.point_avoided` | warning | The case could not be solved at a point, and the search went around it. | Read the issues of that point's run. If the best point is near it, find out why it failed before trusting the result. |
| `parameter.misplaced` | error | A placeholder is not a whole value, stands where no quantity goes, is unquoted inside `{ }` or `[ ]`, or is in a parameter's value. | Write `${name}` as the whole value of a quantity, quoted in flow style: `size: "${h}"`. |
| `parameter.undefined` | error | A placeholder `${name}` names no parameter under `parameters`. | Define the parameter, or use one of the names in `alternatives`. |
| `parameter.unused` | warning | A parameter is defined but no placeholder uses it. | Remove it, or use it as `${name}`. |
| `query.block_required` | error | The run has several physics blocks, and the query does not say which it is about. | Name one of the blocks listed; `contents` lists them too. |
| `query.component_required` | error | A tensor has no single value to draw. | Name one of the components listed, such as `xx`. |
| `query.invalid_request` | error | The query is not one omsys answers, or lacks or has an argument it does not take. | Ask for contents, stats, probe, line, integral, history, convergence or checks, with the arguments each takes. |
| `query.line_outside_mesh` | error | No sample of the line is inside the mesh. | Give a line through the geometry; a number without a unit is in metres. |
| `query.no_results` | error | The run has no results to query, or no diagnostics, since it did not get that far. | Query a run that succeeded; a failed run still has its convergence history. |
| `query.no_step_at_time` | error | The result file has no step at the time given. | Give one of the times listed, in seconds, or leave the time out for the last step. |
| `query.point_outside_mesh` | error | The point is not inside the mesh. | Give a point inside the geometry; a number without a unit is in metres. |
| `query.reader_unavailable` | error | Querying results needs numpy and h5py, which are not installed. | Install omsys with its verify extra: pip install 'omsys[verify]'. |
| `query.unknown_block` | error | The run has no physics block of that name with results of its own. | Use one of the blocks listed, or none for a run of one physics. |
| `query.unknown_component` | error | The field has no component of that name. | Use one of the components listed, or none for a scalar or a vector's magnitude. |
| `query.unknown_field` | error | The run has no result field of that name. | Use one of the fields listed; `contents` lists them. |
| `query.unknown_region` | error | The run's mesh has no region of that name. | Use one of the regions listed; `contents` lists them. |
| `query.unknown_view` | error | The mesh cannot be seen that way. | Use `outside` or `inside` for a mesh in three dimensions, and none for one in two. |
| `query.unsupported_result` | error | The result or mesh file is in a form a query does not read, so it is refused rather than read approximately. | Query a result on cells of order 1 or 2 (triangles, quadrilaterals, tetrahedra, hexahedra), in one piece; or query the whole mesh when its regions cannot be read. |
| `reference.different_region` | error | A field is taken from a physics block on another region. | Give both blocks the same region. |
| `reference.unknown_material` | error | A material name is not defined under `materials`. | Use a defined material (see `alternatives`) or define it. |
| `reference.unknown_physics` | error | A field is taken from a physics block that does not exist, or that does not compute it. | Use the name of a physics block listed in `alternatives`. |
| `reference.unknown_region` | error | A region name is not defined. | Use a defined region (see `alternatives`) or define it under `regions`. |
| `reference.wrong_region_kind` | error | A boundary is used where a domain region is needed, or the reverse. | Use a region of the kind given in `expected`. |
| `run.backend_for_each_block` | error | The backends were named block by block, and not one for each physics block. | Write `--backend BLOCK=NAME,BLOCK=NAME` with each block once, or one name for all. |
| `run.cannot_continue` | error | A run cannot go on from the one named: that run kept no checkpoint, or the case, its files, its end or the backend do not allow it. | Do what the issue says, or run the case from its start. |
| `run.coupling_not_converged` | error | The two solvers of a `strong` coupling did not agree within `max_iterations`. | Shorten the time step, raise `max_iterations`, or change the `acceleration` or which block gives the temperature. |
| `run.directory_not_empty` | error | The run directory already holds files. | Choose a new or empty directory; a run never overwrites another. |
| `run.dry_run_unsupported` | error | The backend cannot count the unknowns of a case without solving it. | Choose a backend whose manifest has `dry_run`; `omsys backends` lists them. |
| `run.environment_unavailable` | error | An environment a run needs could not be started. | Install it, for example with `pixi install -e <name>`. |
| `run.interrupted` | error | The run was interrupted before it finished. | Run the case again in a new directory. |
| `run.missing_result` | error | The backend listed a result file it did not write. | Read the engine log; this is a fault in the backend. |
| `run.no_backend_accepts` | error | `--backend auto` found no installed backend that accepts the case. | Read each backend's reasons in `selection` in run.json; change the case or install a backend that supports it. |
| `run.no_coupled_retry` | error | A coupled run was asked to try alternatives after a failed solve. | Leave out `--retry-alternatives`. |
| `run.not_counted` | error | A backend that offers dry runs finished one without counting any unknowns. | Report it as a fault in the backend. |
| `run.other_block_stopped` | error | The solver of a physics block was stopped or not started, because of another block of the run. | Read the issues of the whole run, which say what happened to the other. |
| `run.record_unreadable` | error | run.json is missing, unreadable or not an omsys-run/v1 record. | Give the directory of a run omsys wrote. |
| `run.report_failed` | warning | The run report could not be written; run.json holds the full record. | Read run.json, or write the report again from it. |
| `run.retried` | warning | With `--retry-alternatives`, an attempt failed and another was made; every attempt is in run.json's `attempts`. | Read the failed attempts in `attempts`; name the setting or backend that worked to make it the case's own. |
| `run.unexpected_error` | error | The run stopped on an error omsys did not expect. | Report it as a fault in omsys or the backend, with the run directory. |
| `run.unknown_field` | error | The backend wrote a result field that is not a field of the case's physics. | Fields must use the catalog's names; this is a fault in the backend. |
| `runner.no_response` | error | A backend step's process ended without returning a result. | Read the step's log; the backend's environment may be missing or broken. |
| `runner.step_raised` | error | A backend step raised an exception. | Read the traceback; report it to the backend's maintainers if the case is valid. |
| `runner.timeout` | error | A backend step ran longer than its time limit and was stopped. | Raise the wall-time limit, or make the case smaller (e.g. a coarser mesh). |
| `schema.conflicting_keys` | error | Keys that belong to different alternatives are used together. | Keep only one of the keys listed in `alternatives`. |
| `schema.duplicate_items` | error | A list holds the same item twice. | Remove the repeated items. |
| `schema.invalid_format` | error | A string does not have the required form (a quantity, a file name, a formula). | Rewrite the value in the form given in `expected`. |
| `schema.invalid_name` | error | A name is not valid: names start with a letter or `_`, then letters, digits or `_`. | Rename it, e.g. `hot_wall`. |
| `schema.invalid_value` | error | A value is not one of those allowed here. | Use one of the values listed in `alternatives`. |
| `schema.missing_key` | error | A required key is missing. | Add the key named in `expected`. |
| `schema.no_matching_form` | error | A value matches none of the forms allowed here. | Use one of the forms described in the schema (`omsys schema`). |
| `schema.out_of_range` | error | A number, a list or a mapping is too small or too large. | Bring it within the bound given in `expected`. |
| `schema.unknown_key` | error | A key is not part of the schema here; unknown keys are never ignored. | Remove the key, or correct its spelling (see `alternatives`). |
| `schema.unsupported_version` | error | The `schema` key names a schema version this omsys cannot read. | Use one of the versions listed in `alternatives`. |
| `schema.wrong_type` | error | A value has the wrong type. | Give a value of the type in `expected`. |
| `study.invalid_quantity` | error | A quantity of a mesh study or a sweep cannot be read or measured. | Write it as `max von_mises_stress in hole`, `integral heat_flux.x in wall` or `probe temperature at 0.1, 20 mm`; for a coupled case end with `of BLOCK`. Of a state of a dynamic system: `max`, `min`, `mean` or `final`, such as `final position`. |
| `study.invalid_request` | error | A mesh study needs a quantity, three meshes or more, and a ratio between them. | Name a quantity; leave the levels and the ratio out for three meshes, each twice as fine. |
| `study.level_failed` | error | The case could not be solved on one of the meshes of the study. | Read the issues of that level's run. Where the coarsest mesh fails, use a smaller `mesh.size` or a smaller ratio. |
| `study.mesh_fixed` | error | The case reads its mesh from a file, so omsys cannot make a coarser one. | Give the geometry and let omsys mesh it, with a `mesh.size`. |
| `study.no_estimate` | warning | The values on the meshes do not behave as an error estimate needs, so none is given. | Try a smaller `mesh.size`. A maximum at a sharp corner or a point support has no limit on finer meshes: measure away from it, or round the corner. |
| `study.no_mesh` | error | A dynamic system has no mesh, so there is nothing to refine. | Use `omsys run`, which checks how much the result depends on the tolerance. |
| `study.not_refined` | error | Two meshes of the study are nearly the same. | Something other than `mesh.size` sets the elements: use a smaller size, or a geometry file without sizes of its own. |
| `sweep.invalid_request` | error | A sweep needs parameters with their values, and a quantity to measure. | Vary a parameter as `size=5 mm, 10 mm`, each parameter and each value once, and name a quantity such as `max temperature`. |
| `sweep.point_failed` | error | The case could not be solved for one point of a sweep, or for one sample of an uncertainty run. | Read the issues of that point's run. A sweep solves the other points all the same. |
| `sweep.unknown_parameter` | error | The case has no parameter of the name to vary. | Name the value under `parameters` in the case, and write `${name}` where it goes. |
| `sweep.unused_parameter` | error | Nothing in the case uses the parameter to vary, so every run would be the same. | Write `${name}` where the value goes. |
| `system.no_scale` | error | A state starts from 0 and has no `scale`, so nothing says what size of error matters. | Give `scale`, a typical size of the state. |
| `system.reserved_name` | error | A state or a constant has a name that already means something in a rate, such as `t` or `pi`, or that another one has. | Give it another name. |
| `system.wrong_dimension` | error | A rate does not have the dimension of its state over time, or adds up what has different dimensions. | Check the units of the constants, and that no factor is missing. |
| `uncertainty.invalid_request` | error | An uncertainty run needs a distribution for each uncertain parameter, a quantity to measure, and 10 to 1000 samples. | Write a distribution as `k=normal(45 W/(m*K), 3 W/(m*K))`, `size=uniform(9 mm, 11 mm)` or `k=lognormal(45 W/(m*K), 0.1)`, one for each parameter. |
| `units.bare_number` | warning | A plain number, read as SI (reported in strict mode only). | Give the value with a unit to make it explicit. |
| `units.below_absolute_zero` | error | An absolute temperature is below 0 K. | Give a temperature of at least 0 K. |
| `units.delta_for_absolute` | error | A temperature-difference unit is used for an absolute temperature. | Use K, degC or degF. |
| `units.offset_unit` | error | A coefficient of a weak form is in a unit whose zero is not zero, such as degC, and nothing says whether it is a temperature or a difference of two. | Give it in K. |
| `units.unknown_unit` | error | A unit is not known, or the value is not a number with a unit. | Write a number followed by a unit, e.g. `2 mm`, `20 degC`, `45 W/(m*K)`. |
| `units.wrong_dimension` | error | A unit has the wrong dimension for this quantity. | Use a unit of the dimension in `expected`. |
| `verify.invalid_benchmark` | error | The benchmark file is not a valid omsys-benchmark/v1 file, or the case it names cannot be read or refined. | Correct the benchmark at the pointer given; `omsys schema benchmark` prints its schema. |
| `verify.level_failed` | error | The run of one level, or of the case run once, did not succeed, so the rules cannot be judged. | Read the issues in that level's run.json. |
| `verify.not_refined` | error | The levels of a rate rule do not refine: a level did not have more cells, or a shorter time step, than the one before. | Choose values that refine at every step. |
| `verify.reader_unavailable` | error | Measuring results needs numpy and h5py, which are not installed. | Install omsys with its verify extra: pip install 'omsys[verify]'. |
| `verify.rule_failed` | error | A benchmark rule was not met, or could not be evaluated. | Investigate the backend or the benchmark; changing a tolerance needs review (ADR 0032). |
| `verify.unsupported_result` | error | A result cannot be measured: it lacks the field or the step asked for, is not in one piece, holds non-finite values, has no node at a published value's point, does not hold a published profile's points or component, or, for the L2 norm, is not on linear triangles or tetrahedra. | Measure a result the error measure reads (ADR 0062). |
| `weak_form.no_unknown` | error | No integral over the block's region has the unknown. | Add the integral that says what `u` does inside the region. |
| `weak_form.not_determined` | error | The form and the conditions leave the unknown open up to a constant. | Add a `value` condition on some boundary. |
| `weak_form.not_linear_in_v` | error | The test function is missing from a term, stands in it twice, or is inside a function. | Write every term with `v` or `grad(v)` once. |
| `weak_form.reserved_name` | error | A coefficient has a name that already means something in a weak form, such as `u` or `pi`. | Give the coefficient another name. |
| `weak_form.wrong_dimension` | error | What is added up, or the integrals of a form, have different physical dimensions. | Check the units of the coefficients, and that no factor is missing. |
| `weak_form.wrong_rank` | error | A vector stands where a scalar is needed or the other way round, or two vectors have different numbers of components. | Use `dot(a, b)` for the product of two vectors; the integrand must be a scalar. |
