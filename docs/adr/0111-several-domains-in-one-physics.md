# 0111. One physics on several domains, each with its material

- Status: Accepted
- Date: 2027-01-02
- Amends: [0047](0047-physics-section-and-heat-transfer.md) (a physics had one region and one material), [0067](0067-capability-manifest-platforms-and-characters.md) (the manifest gains `several_domains`), [0054](0054-gmsh-mesher.md) (domains left out)

## Context

A physics block named one region and one material. A wall with insulation, a bonded joint or a chip on a board could not be written, short of a formula in the position that jumps at each interface ([#135](https://github.com/omsys-project/omsys/issues/135)). A domain without a physics was refused, with no way to say that it is meant.

## Decision

```yaml
mesh: { generator: gmsh, size: 20 mm, leave_out: [air] }
physics:
  wall:
    type: heat_transfer
    materials: { brick: masonry, insulation: foam }
```

- **`materials` maps each domain to its material,** in place of `region` and `material`. Giving both forms is an error, `model.region_and_materials`. It is for `heat_transfer` and `linear_elasticity`; a flow has one fluid.
- **The field is continuous across the interface, and so is the flux or the traction.** That is perfect contact: no thermal contact resistance, no gap and no slip. Conditions stay on the whole block, and a `source` or `body_force` acts on every domain of it.
- **The domains must share the boundary between them.** Two parts that touch in a CAD file may each have a face of their own there. Their meshes would not join and the solve would treat them as separate bodies, so this is refused with `mesh.domains_not_joined`.
- **A condition that needs an outside is refused inside.** A flux, convection, traction or pressure on a boundary with the body on both sides is `mesh.condition_inside_the_body`. The engines left it out without a word. A temperature or displacement may be held there.
- **A domain is left out only on purpose,** with `mesh.leave_out`. It gets no cells, and its boundary with the rest becomes an outer boundary. A domain that is neither solved on nor left out is still refused.
- **Every check is made per domain:** the range of a varying property, the cover of a table, the strain by Hooke's law, the yield strength and the temperature limits, each with that domain's material. The heat and force balances add the domains up.
- **A manifest says `several_domains`** for each physics, false when left out, so a backend written before refuses with `backend.unsupported_domains`. FEniCSx and MFEM take several. OpenFOAM does not.
- **The stress at an interface is an average, and the run says so.** Stress jumps where the stiffness does, and omsys writes one value per node. A run with two elastic materials has the warning `backend.stress_smoothed`. The displacement is not affected.

## Alternatives rejected

- **One physics block per domain, joined by a coupling.** The coupling iterates between two engines. Here one linear system holds both domains, which is exact and cheaper.
- **Several blocks of the same physics in one case, without a coupling.** What passes between them would have to be guessed.
- **Leaving out any domain that no physics names.** A forgotten part would then vanish from the model without a word.
- **Stress with two values at the interface nodes.** It needs result files with discontinuous fields, and every query on them must then say which side it means. It may come later.

## Consequences

- A coupled run takes one domain per block, `coupling.several_domains`.
- A source that differs between domains is written as a formula in the position until blocks take conditions per domain.
- Contact resistance, interference fits and debonding need an interface condition, which omsys does not have.
