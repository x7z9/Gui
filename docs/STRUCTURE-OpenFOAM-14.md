# OpenFOAM v14 (openfoam.org) — complete file-structure map

Everything below is derived from the checked-out trees in this repository:

```
Gui/
├── OpenFOAM-14/            # the solver sources  (17,599 files, 204 MB, 9,322 .C/.H, ~1.68 M lines)
├── thirdparty/             # ThirdParty-14      ( 4,574 files,  48 MB)
├── SOURCE.md               # provenance + checksums of both archives
└── docs/STRUCTURE-OpenFOAM-14.md   # this file
    docs/tree-OpenFOAM-14.txt       # machine-generated `tree -L 3` of both trees
```

Contents: [1 top level](#1-top-level-of-openfoam-14) ·
[2 `src/`](#2-src--the-library-tree-44-entries-162-library-targets-overall) ·
[3 `applications/`](#3-applications) ·
[4 case structure](#4-case-structure-tutorials-test-and-any-user-case) ·
[5 `etc/`](#5-etc--environment-and-dictionary-library) ·
[6 `wmake/`](#6-wmake--the-build-system) ·
[7 `thirdparty/`](#7-thirdparty-thirdparty-14) ·
[8 rules of thumb](#8-counting--naming-rules-worth-remembering) ·
[9 reading order](#9-reading-order-for-the-guinext-steps)

Two ideas explain almost the whole layout:

1. **The tree mirrors the build order and the C++ include paths.** Each top-level
   directory is one `wmake` target or one library family; compile order is literally
   written out in the `Allwmake` scripts.
2. **A "case" is data, the tree is code.** `0/`, `constant/`, `system/` + time
   directories belong to a *case*; the source tree supplies the *solvers*, *models*,
   *boundary conditions*, *function objects* and *dictionaries* that a case selects
   by name at run time (run-time selection tables).

---

## 1. Top level of `OpenFOAM-14/`

| Entry | Role | Size / files |
|---|---|---|
| `Allwmake` | Top-level build driver: `wmake/src` → `ThirdParty-14` → `src/` → `applications/` | 1.1 KB |
| `applications/` | Solvers (thin apps + solver *modules*), utilities, legacy solvers, `test/` unit programs | 21 MB / 2,636 |
| `src/` | All libraries (`libOpenFOAM`, `libfiniteVolume`, models, mesh, …) | 55 MB / 7,723 |
| `tutorials/` | 260 runnable cases + `resources/` (blockMeshDicts, geometry, thermo data) | 100 MB / 5,617 |
| `etc/` | Environment (`bashrc`, `cshrc`, `config.sh/`, `config.csh/`), annotated dictionaries (`caseDicts/`), code templates, thermo data | 4.4 MB / 594 |
| `wmake/` | The build system (bash + GNU make): rules per compiler/platform, makefiles, scripts | 463 KB / 145 |
| `test/` | Regression/integration cases for IO, dictionaries, mesh tools, thermo, multiphase | 5.9 MB / 775 |
| `bin/` | 70 shell scripts (`bin/tools/` holds the sourced function libraries): ~32 helper tools (`foamRunTutorials`, `foamJob`, `foamLog`, `foamMonitor`, `foamCloneCase`, `foamNew*`, `foamGet`, `foamInfo`, `foamEtcFile`, …) + ~38 legacy-name wrappers (`interFoam` → `foamRun -solver incompressibleVoF`, `buoyantFoam` → `foamRun -solver fluid`, …) | 513 KB / 90 |
| `doc/` | Doxygen config + `Guides/OpenFOAMUserGuide-{A4,USletter}.pdf` + style guide | 18 MB / 14 |
| `COPYING` | GPL-3.0 | |
| `README.org` | Entry page: about, copyright, download/docs/bug links | |
| `.gitignore` | ignores `lnInclude/`, `platforms/`, objects, build dirs | |

`lnInclude/` directories are **not** in the repo — `wmakeLnIncludeAll` creates them
(symlink farms of every `.H` in a library) at build time, which is why nothing is
present here under that name.

### Build chain (`Allwmake`)

```
OpenFOAM-14/Allwmake
 ├─ (cd wmake/src && make)          # wmkdep, dirToString
 ├─ thirdparty/Allwmake             # Scotch + Zoltan (+ optional cmake/gcc/LLVM/ParaView/Mesa)
 ├─ src/Allwmake                    # libraries, in dependency order (see §3)
 └─ applications/Allwmake           # wmake -all solvers → modules → legacy → utilities
```

`src/Allwmake` order (verbatim sequence, abbreviated): `Pstream` → `OSspecific/POSIX` →
`OpenFOAM` → `fileFormats` → `surfMesh` → `triSurface` → `meshTools` →
`dummyThirdParty` → `finiteVolume` → `ODE` → `physicalProperties` →
`thermophysicalModels` → `tracking` → `lagrangian/basic` → `Lagrangian` → `generic` →
`sampling` → `meshCheck` → `pointMeshMovers` → `mesh/extrudeModel` → `polyTopoChange` →
`conversion` → `parallel` → `fvMeshStitchers` → `fvMeshMovers` → `fvMeshTopoChangers` →
`fvMeshDistributors` → `randomProcesses` → `twoPhaseModels` → `multiphaseModels` →
`MomentumTransportModels` → `ThermophysicalTransportModels` → `radiationModels` →
`reactionModels` → `mesh` (blockMesh/snappyHexMesh) → `renumber` →
`fvAgglomerationMethods` → `fvConstraints` → `fvModels` → `functionObjects` →
`lagrangian` → `Lagrangian` → `rigidBodyMotion` → `specieTransfer` →
`atmosphericModels` → `waves`.

`applications/Allwmake`: `solvers` → `modules/Allwmake` → `legacy` → `utilities`.

---

## 2. `src/` — the library tree (44 entries, 162 library targets overall)

`src/<Area>/Make/{files,options}` + a source subtree each; `LIB = $(FOAM_LIBBIN)/lib<Name>`
in `Make/files` names the artefact, `EXE_INC`/`LIB_LIBS` in `Make/options` its deps.
Some areas (e.g. `MomentumTransportModels`, `thermophysicalModels`, `lagrangian`) are
*collections* with an `Allwmake` that descends into several concrete libraries.

### Core (`src/OpenFOAM` → `libOpenFOAM`, 1,687 files)

| Sub-dir | Contents |
|---|---|
| `primitives/` | `Scalar`, `Vector`, `Tensor`, `SymmTensor`, `SphericalTensor`, `DiagTensor`, `Tensor2D`/`Vector2D`, `complex`, `quaternion`, `septernion`, `spatialVectorAlgebra`, `MatrixSpace`, `Tuple2/3`, `strings/` (`word`, `fileName`, `stringOps`, `wordRe`), `ints/`, `bools/`, `ranges/`, `hashes/` (SHA1), `randomGenerator`, `functions/` (**Function1** and **Function2** run-time functions: `constant`, `table`, `ramp`, `polynomial`, `sine`, `csvFile`, `coded`…), `transform/`, `polynomialEqns/` (`cubicEqn`, `quadraticEqn`), `Barycentric` |
| `containers/` | `Lists/` (`List`, `PtrList`, `DynamicList`, `FixedList`, `PackedList`, `SortableList`, `IndirectList`, `UIndirectList`, `SubList`, `SlicedList`, `ListOps`), `Dictionaries/` (`dictionary`, `entry`, `primitiveEntry`, `functionEntries/` incl. `#include`, `#includeIfPresent`, `#inputMode`, `#calc`, `#codeStream`, `#ifeq`), `HashTables/` (`HashTable`, `HashPtrTable`, `HashSet`, `Map`), `LinkedLists/`, `Circulators/`, `NamedEnum/`, `Identifiers/` |
| `db/` | `Time`, `objectRegistry`, `regIOobject`, `IOobject`/`IOobjectList`, `IOobjects/IOdictionary`, `IOstreams/` (`token`, `IOstream`, `ISstream`, `OSstream`, `IFstream`, `OFstream`, `gzstream`, `StringStreams`, `Pstreams/`), `functionObjects/` (base classes, `functionObjectList`, log handling), `dynamicLibrary/` (`dlLibraryTable`, **`dynamicCode`**, **`codedBase`**, `compileTemplate` — this is what makes `#codeStream`/`coded` BCs work), `runTimeSelection/`, `Callback(Registry)/`, `error/`, `typeInfo/` |
| `meshes/` | `polyMesh/` (polyMesh, `polyPatches/{basic,constraint,derived}` → `coupled`, `cyclic`, `cyclicSlip`, `empty`, `processor`, `processorCyclic`, `symmetry`, `symmetryPlane`, `wedge`, `internal`, `wall`, `nonConformalCyclic`, `jumpCyclic`; `globalMeshData/`, `syncTools/`, `polyMeshTetDecomposition/`, maps `polyTopoChangeMap`, `polyMeshMap`, `polyDistributionMap`), `primitiveMesh/`, `meshShapes/` (`face`, `cell`, `cellShape`, `cellModeller`, `edge`), `zones/`, `zoneGeneration/`, `multiRegion/`, `lduMesh/`, `boundBox`, `treeBoundBox`, `pointConstraint`, `bandCompression`, `preservePatchTypes` |
| `matrices/` | `LduMatrix/` (`Smoothers/`, `Preconditioners/`, `Solvers/`: CG, PBiCG, GAMG, smoothSolver, diagonalSolver, …), `lduMatrix`, `solverPerformance` |
| `fields/` | `Field`, `FieldFields`, `DynamicField`, `UniformField`, `zeroField`, `oneField`, typed fields (`scalarField`, `vectorField`, `tensorField`, `symmTensorField`, `sphericalTensorField`, `diagTensorField`, `quaternionField`, `triadField`, `complexFields`) and their `*IOField` variants, `fieldMappers/`, `transformField` |
| `algorithms/` | `indexedOctree`, `dynamicIndexedOctree`, `pointInCell`, `polygonTriangulate`, `boundSphere`, **`solutionControl`** |
| `interpolations/` | `interpolationWeights` (`linear`, `step`, `spline`) |
| `distributions/` | `uniform`, `normal`, `multiNormal`, `fixedValue`, `multiFixedValue`, `exponential`, `RosinRammler`, `standardNormal`, `tabulatedDensity`, `tabulatedCumulative` |
| `global/` | `argList` (CLI), `clock`, `etcFiles` (`foamEtcFile`), `constants`, `fileOperations/` (`uncollated`, `masterUncollated`, `collated` + `hostCollated` — the `fileHandler` mechanism), `Cver`, `version` |
| `OSspecific/POSIX` | `clockTime`, `cpuTime`, `memInfo`, `signals` → `libOSspecific.o` |
| `Pstream/` | `dummy` (serial) and `mpi` (OpenMPI/MPICH/…) → `libPstream` |
| others | `dimensionSet/`, `dimensionedTypes/`, `unitSet/` (SI + USCS units), `symbols/`, `include/` (widely included `*.H`: `createTime.H`, `setRootCase.H`, `createMesh.H`, …), `typeName/`, `memory/`, `geometry/splines/` (`BSpline`, `CatmullRomSpline`) |

### Finite-volume core (`src/finiteVolume` → `libfiniteVolume`, 1,583 files)

| Sub-dir | Contents |
|---|---|
| `fields/` (754 files) | `GeometricFields/`, `DimensionedFields/`, `UniformGeometricFields/`, `ReadFields/`, `OldTimeField/`, **`fvPatchFields/`**: `basic/` (`fixedValue`, `fixedGradient`, `zeroGradient`, `mixed`, `calculated`, `extrapolatedCalculated`, `coupled`, `basicSymmetry`, `directionMixed`, `sliced`, `transform`), `constraint/` (`cyclic`, `cyclicSlip`, `empty`, `internal`, `jumpCyclic`, `nonConformalCyclic`, `nonConformalError`, `nonConformalProcessorCyclic`, `processor`, `processorCyclic`, `symmetry`, `symmetryPlane`, `wedge`), `derived/` (85 model BCs: `inletOutlet`, `pressureInletOutletVelocity`, `totalPressure`, `waveTransmissive`, `advective`, `fixedFluxPressure`, `prghPressure`, `movingWallVelocity`, `turbulentIntensityKineticEnergyInlet`, …), `fvFieldSources/` (the newer field-source framework), `pointPatchFields/`, `fvsPatchFields/` |
| `finiteVolume/` | `fvMesh` kernels, `fvc` (explicit) / `fvm` (implicit) operators, `fvsPatchField`, `surfaceFields`, `solver`/`solverPerformance` |
| `fvMatrices/` | `fvMatrix`, `fvScalarMatrix`, `fvVectorMatrix`, `fvMatrices`, `solvers/` (`fvMatrixSolve`, `smoothSolver`, `diagonalSolver`, `GAMG`/`PCG`/`PBiCG` wrappers) |
| `interpolation/` | `surfaceInterpolation` (all `div`/`grad`/`laplacian`/`snGrad` schemes: upwind, linear, limitedLinear, vanLeer, MUSCL, LUST, cubic…), `volPointInterpolation`, `mapping/` (mesh-to-mesh), `interpolatePointToCell` |
| `cfdTools/` (152 files) | Case-level helper headers used by every solver: `createControl.H`, `createFields.H`, `createDyMControls.H`, `readGravitationalAcceleration.H`, `CorrectPhi.H`, `continuityErrs.H`, `CourantNo.H`, `alphaEqn.H`, `UEqn.H`, `pEqn.H`, … |
| `algorithms/` | `ddtScheme`/`ddtSup` (time schemes: Euler, backward, CrankNicolson, steadyState, localEuler, CoEuler) |
| `solver/` | `solver.C/H` — the run-time-selectable solver base used by `foamRun` modules |
| `pointMesh/` | point-based mesh and point fields |
| `functionObjects/` | small FO pieces that must live in `libfiniteVolume` |
| `surfaceMesh/`, `fvMeshToFvMesh/`, `cfdTools/` | surface meshes, mesh-to-mesh mapping, shared case utilities |

### Mesh & geometry libraries

| Library | Source area | Key content |
|---|---|---|
| `libmeshTools` | `src/meshTools` (433) | `meshSearch`, `indexedOctree`, `triSurface` search, `patchToPatch`/`patchIntersection`/`nonConformal` (AMI successor), `cellsToCells`, `meshToMesh`, `cutPoly`/`cutTriTet`, `topoSets`, `searchableSurfaces`, `regionSplit`, `layerInfo` (snappy layers), `twoDPointCorrector`, `zoneGenerators`, `coordinateSystems`, `mappedPatches` |
| `libblockMesh`, `libsnappyHexMesh`, `libextrudeModel` | `src/mesh` | `blockMesh/` (block/cylinder/sphere/… mesh generators), `snappyHexMesh/` (castellate/snap/layer), `extrudeModel` |
| `libpolyTopoChange` | `src/polyTopoChange` | topology-change machinery (`polyTopoChange`, `removeCells`, `attachPolyTopoChanger`, …) |
| `libtriSurface`, `libsurfMesh` | `src/triSurface`, `src/surfMesh` | triangulated surfaces, `MeshedSurface`, `UnsortedMeshedSurface` |
| `libfileFormats` | `src/fileFormats` | readers/writers for `nas`, `obj`, `starcd`, `vtk` |
| `libconversion` | `src/conversion` | generic `meshReader`/`meshWriter` framework, `mergedCyclic`, `polyDualMesh` |
| `libmeshCheck` | `src/meshCheck` | mesh-quality checks used by `checkMesh` |
| `libsampling` | `src/sampling` | `sampledSet` (`line`, `circle`, `patchCloud`…), `sampledSurface`, `probes`, `coordSet`, `cutPlot` |
| `librenumberMethods` | `src/renumber` | `Sloan`, `random`, `reverseCuthillMcKee`, manual renumbering |
| `libfvMeshStitchers`, `libfvMeshMovers*`, `libfvMeshTopoChangers`, `libfvMeshDistributors`, `libpointMeshMovers`, `libsixDoFRigidBodyMotion_pointMeshMovers` | `src/fvMesh*`, `src/pointMeshMovers` | conformal-coupling stitcher, mesh motion (`fvMotionSolvers`, `inkJet`, `interpolator`, `multiValveEngine`), topological changers (`refiner`, `meshToMesh`), load balancing (`distributor`, `loadBalancer`) |
| `libpolyDualMesh`, `libdynamicMesh`-style libs | see above | |

### Modelling libraries

| Library family | Source area | Content |
|---|---|---|
| `libMomentumTransportModels` + `lib{incompressible,compressible,phase*}` | `src/MomentumTransportModels` (236) | base `momentumTransportModel`, `laminar`, `eddyViscosity`, `linearViscousStress`, `nonlinearEddyViscosity`, `ReynoldsStress`, **`RAS/`** (`kEpsilon`, `kOmega`, `kOmegaSST`, `realizableKE`, `RNGkEpsilon`, `SpalartAllmaras`, `kkLOmega`, `qZeta`, `LienCubicKE`, `LamBremhorstKE`, `ShihQuadraticKE`, …), **`LES/`** (`Smagorinsky`, `WALE`, `dynamicKEqn`, `kEqn`, `oneEqEddy`, `SpalartAllmarasDDES/IDDES`, …), plus `derivedFvPatchFields/` (`nutkWallFunction`, `nutUSpaldingWallFunction`, …) |
| `libthermophysicalModels` family | `src/thermophysicalModels` (539) | `basic/` (`basicThermo`, `fluidThermo`, `psiThermo`, `rhoThermo`, `liquidThermo`), `specie/` (`equationOfState/`: `perfectGas`, `pengRobinson`, `incompressiblePerfectGas`…; `thermo/`: `hConst`, `janaf`, `hPolynomial`, `eConst`…; `transport/`: `const`, `sutherland`, `polynomial`, `WLF`…; `reaction/`), `chemistryModel`, `multicomponentThermo`, `solidThermo`, `saturationModels`, `thermophysicalProperties` |
| `libThermophysicalTransportModels` family | `src/ThermophysicalTransportModels` | laminar/eddy thermal diffusivity models (`const`, `unityLewisFourier`, `eddyDiffusivity`, `nonUnityLewisEddyDiffusivity`), phase variants |
| `librigidBodyDynamics`, `libsixDoFRigidBody*`, `librigidBodyState`, `librigidBodyForces`, `librigidBodyMeshMotion` | `src/rigidBodyMotion` (188) | rigid-body kinematics/solvers for 6-DoF motion, restraints, propulsion |
| `libODE` | `src/ODE` | ODE solvers (`RK`, `KRR4`, `SIBS`, `Rosenbrock`) |
| `libphysicalProperties` | `src/physicalProperties` | `physicalProperties` dictionary wrapper |
| `libradiationModels` | `src/radiationModels` | `P1`, `fvDOM`, `viewFactor`, `constantAbsorptionEmission`, `greyMeanAbsorptionEmission` |
| `libreactionModels` | `src/reactionModels` | `Arrhenius`, `EDC`, `PaSR`, `laminar`, `zerothOrder`/`unity` mixtures |
| `libspecieTransfer` / mass transfer | `src/specieTransfer` | inter-region species transfer models |
| `libtwoPhaseModels` family | `src/twoPhaseModels` | `twoPhaseMixture`, `twoPhaseProperties`, `interfaceProperties`, `interfaceCompression`, `incompressibleTwoPhases`, `compressibleTwoPhases`, `incompressibleCavitation`, `compressibleCavitation`, `compressibleInterfaceProperties` |
| `libmultiphaseProperties` | `src/multiphaseModels` | `multiphaseProperties` for Euler–Euler |
| `libatmosphericModels` | `src/atmosphericModels` | `atmBoundaryLayer`, ABL inlet/roughness BCs |
| `libwaves` | `src/waves` | wave models (Airy, Stokes, solitary) + `waveMaker`/`shallowWater` BCs |
| `libfvModels`, `libinterRegionFvModels`, `libpropellerDisk`, `librigidBodyPropellerDisk`, `librotorDisk`, `libsixDoFAcceleration`, `libactuationDisk` | `src/fvModels` (120) | `general/`: `semiImplicitSource`, `massSource`, `volumeSource`, `heatSource`, `buoyancyForce`, `buoyancyEnergy`, `porosityForce`, `volumeBlockage`, `solidificationMelting`, `massTransfer`, `phaseChange`, `effectivenessHeatExchanger`, `viscousHeating`, `codedFvModel`, `acceleration`, `actuationDisk`, `radialActuationDisk`, `zeroDimensionalMassSource`, `phaseLimitStabilisation`, solid conduction/equilibrium; `interRegion/`: `heatTransfer`, `interRegionModel`, `interRegionPorosityForce` |
| `libfvConstraints` | `src/fvConstraints` | `bound`, `fixedValue`, `fixedTemperature`, `limitMag`, `limitPressure`, `limitTemperature`, `meanVelocityForce`, `zeroDimensionalFixedPressure` |
| `libfieldFunctionObjects`, `libforces`, `libsolverFunctionObjects`, `libutilityFunctionObjects`, `liblagrangianFunctionObjects`, `lib*CloudFunctionObjects`, `librigidBodyState` | `src/functionObjects` (231), `src/Lagrangian` (522), `src/lagrangian` (679) | `field/`: `fieldAverage`, `fieldMinMax`, `fieldExpression`, `grad`, `div`, `mag`, `vorticity`, `Q`, `Lambda2`, `wallShearStress`, `yPlus`, `wallHeatFlux`, `streamlines`, `surfaceInterpolate`, `cutLayerAverage`, `histogram`, `turbulenceFields`, …; `forces/`: `forces`, `forceCoeffs`, `pressureCoeffs`; `solvers/`: residuals, `solverInfo`, `time`, `scalarTransport`; `utilities/`: `abort`, `systemCall`, `writeObjects`, `checkMesh`, `delete`, … |
| `liblagrangian*`, `libDSMC`, `libsolidParticle`, `libmolecularDynamics`, `libparcel` clouds | `src/lagrangian` | `parcel/` (`clouds/`: `reactingCloud`, `spray`, `MPPIC`…, `submodels/` dispersion, drag, breakup, heat transfer, reactions), `solidParticle/`, `DSMC`, `molecularDynamics`, `basic/` |
| `libgenericFields`, `libgenericFvFields`, `libgenericFvPatches`, `libgenericPatches`, `libgenericLagrangianFields/Patches` | `src/generic` | type-erased (non-templated) field / patch / source interfaces — the basis of the user-facing "generic" BC/source framework |
| `libparallel` | `src/parallel/parallel` | `domainDecomposition`, `multiDomainDecomposition`, `fieldDecomposer`/`fieldReconstructor`, `processorRunTimes` |
| `libdecompositionMethods` + `lib{scotch,ptscotch,metis,parMetis,zoltan}Decomp` | `src/parallel/decompose` | `hierarchical`, `manual`, `simple`, `structured`, `multiLevel`, `random`, `scotch`/`ptscotch`, `metis`/`parMetis`, `zoltan`, `none` |
| `libdistributed` | `src/parallel/distributed` | distributed triSurface / parallel surface handling |
| `libdummyThirdParty` (`lib{metis,scotch,ptscotch,MGridGen}Decomp` stubs) | `src/dummyThirdParty` | lets `meshTools` link when the real decomposition libs are absent |
| `libtracking` | `src/tracking` | particle tracking through meshes |
| `librandomProcesses` | `src/randomProcesses` | turbulence digital-filter / OU process helpers |
| `libfvAgglomerationMethods`, `libpairPatchAgglomeration`, `libMGridGenGAMGAgglomeration` | `src/fvAgglomerationMethods` | agglomeration strategies for the GAMG solver |
| `libconversion`, `libOSspecific`, `libPstream` | see above | |

---

## 3. `applications/`

```
applications/
├── Allwmake            # solvers → modules → legacy → utilities
├── solvers/            # 5 "thin" executables
│   ├── foamRun         #   ← THE solver: dispatches to a solver module (controlDict `solver <name>` or -solver)
│   ├── foamMultiRun    #   multi-region/multi-solver driver (regionSolvers)
│   ├── potentialFoam   #   potential-flow initialiser
│   ├── boundaryFoam    #   1-D turbulent boundary-layer solver
│   └── chemFoam        #   0-D chemistry ignition solver
├── modules/            # 24 run-time-selectable solver modules → lib*solver.so
├── legacy/             # unreconstructed older solvers still built (icoFoam, laplacianFoam, mhdFoam, PDRFoam, …)
├── utilities/          # mesh / pre / post / surface / parallel / thermo / misc tools (279 EXE targets overall)
└── test/               # 125 standalone test programs
```

### Solver modules (`applications/modules/` → `lib<name>Solver`)

| Module | Executed as | Scope |
|---|---|---|
| `fluid` | `foamRun -solver fluid` | general compressible/transient or steady (replaces rhoPimpleFoam, rhoSimpleFoam, buoyantFoam, …) |
| `incompressibleFluid` | `-solver incompressibleFluid` | single-phase incompressible (replaces simpleFoam/pimpleFoam/…) |
| `isothermalFluid` | `-solver isothermalFluid` | incompressible + buoyancy (Boussinesq) |
| `multicomponentFluid` | `-solver multicomponentFluid` | multi-species transport/combustion (replaces reactingFoam) |
| `shockFluid` | `-solver shockFluid` | density-based compressible (replaces rhoCentralFoam) |
| `solid` | `-solver solid` | solid thermo-elastic solver base |
| `solidDisplacement` | `-solver solidDisplacement` | linear-elastic stress (replaces solidDisplacementFoam) |
| `multiphaseEuler` | `-solver multiphaseEuler` | Euler–Euler multi-phase (largest module, 580 files) |
| `incompressibleDriftFlux` | `-solver incompressibleDriftFlux` | drift-flux mixture |
| `incompressibleDenseParticleFluid` | `-solver incompressibleDenseParticleFluid` | MP-PIC dense particles |
| `XiFluid` | `-solver XiFluid` | combustion with flame-wrinkling `Xi` (replaces XiFoam) |
| `VoFSolver`, `twoPhaseVoFSolver`, `multiphaseVoFSolver` | base libraries | shared VOF machinery |
| `incompressibleVoF`, `compressibleVoF`, `incompressibleMultiphaseVoF`, `compressibleMultiphaseVoF` | `-solver …` | interface capturing (replace interFoam, compressibleInterFoam, multiphaseInterFoam) |
| `film`, `isothermalFilm` | `-solver …` | thin-film / liquid-film flows |
| `movingMesh` | `-solver movingMesh` | mesh-motion-only (no flow) |
| `basicFluidSolver`, `functions` | support libs | shared fluid-solver base, FO support |

Each module is a normal wmake target: `<Module>/Make/files` (+ `options`), sources
`.C/.H` (+ sub-directories for models, `derivedFvPatchFields/`, `fvModels/`,
`functionObjects/`), `Allwmake` where a module has its own dependencies. Example:
`incompressibleVoF/Make/files` → `LIB = $(FOAM_LIBBIN)/libincompressibleVoFSolver`.

### `utilities/` (51 MB → 279 executables from `src`+`applications`)

| Group | Examples |
|---|---|
| `mesh/generation` | `blockMesh`, `snappyHexMesh`, `extrudeMesh`, `extrude2DMesh`, `extrudeToRegionMesh`, `zeroDimensionalMesh` |
| `mesh/manipulation` (24) | `checkMesh`, `createPatch`, `createBaffles`, `mergeBaffles`, `splitBaffles`, `createZones`, `createNonConformalCouples`, `refineMesh`, `renumberMesh`, `reorderPatches`, `mergeMeshes`, `splitMeshRegions`, `singleCellMesh`, `autoPatch`, `deformedGeom`, `flattenMesh`, `insideCells`, `mirrorMesh`, `polyDualMesh`, `objToVTK`, `splitMesh`, `zipUpMesh` |
| `mesh/conversion` | `gmshToFoam`, `fluent3DMeshToFoam`, `fluentMeshToFoam`, `star3ToFoam`, `star4ToFoam`, `ideasUnvToFoam`, `ansysToFoam`, `cfx4ToFoam`, `netgenNeutralToFoam`, `plot3dToFoam`, `tetgenToFoam`, `kivaToFoam`, `sammToFoam`, `datToFoam`, `mshToFoam`, `vtkUnstructuredToFoam`, `foamMeshToFluent`, `foamToStarMesh`, `foamToSurface`, `writeMeshObj` |
| `preProcessing` | `setFields`, `mapFields`, `mapFieldsPar`, `createExternalCoupledPatchGeometry`, `boxTurb`, `applyBoundaryLayer`, `setAtmBoundaryLayer`, `setWaves`, `viewFactorsGen`, `foamSetupCHT`, `faceAgglomerate`, `snappyHexMeshConfig`, `dsmcInitialise`, `engineSwirl`, `mdInitialise` |
| `postProcessing` | `foamPostProcess` (run any FO from the CLI), `dataConversion/`: `foamToVTK`, `foamToEnsight`, `foamToEnsightParts`, `foamToGMV`, `foamToTecplot360`, `foamToTetDualMesh`, `foamDataToFluent`, `smapToFoam`; `noise/`: `noise`; `lagrangian/`: `particleTracks`, `steadyParticleTracks`; `miscellaneous/`: `temporalInterpolate`, `pdfPlot`, `engineCompRatio`; `graphics/`: ParaView (`PVReaders`) and EnSight readers |
| `surface` (29) | `surfaceCheck`, `surfaceMeshInfo`, `surfaceMeshImport`/`Export`/`Convert`/`Triangulate`, `surfaceFeatureExtract`(+`Convert`), `surfaceFeatures`, `surfaceAdd`, `surfaceBooleanFeatures`, `surfaceCoarsen`, `surfaceClean`, `surfaceRedistributePar`, `surfaceRefineRedGreen`, `surfaceSplitByPatch/Topology`, `surfaceOrient`, `surfaceTransformPoints`, `surfaceHookUp`, `surfaceInertia`, `surfaceFind`, `surfaceAutoPatch`, `surfacePointMerge`, `surfaceRenamePatch`, `surfaceToPatch`, `surfaceSubset`, `surfaceSplitNonManifolds`, `surfaceLambdaMuSmooth` |
| `parallelProcessing` | `decomposePar`, `reconstructPar`, `redistributePar` |
| `thermophysical` | `adiabaticFlameT`, `equilibriumFlameT`, `equilibriumCO`, `mixtureAdiabaticFlameT`, `chemkinToFoam` |
| `miscellaneous` | `foamDictionary`, `foamFormatConvert`, `foamListTimes`, `foamToC`, `foamUnits`, `patchSummary` |
| `deprecated` | `changeDictionary`, `topoSet` (+ their source sub-dirs, 124 files) — replaced by `foamDictionary`/`-dict` options and `topoSet` sources now under `mesh/manipulation`/`createZones` |

### `applications/test/` (125 programs)
Pure unit/demo executables used during development: containers (`List`, `HashTable`,
`PackedList`, `Dictionary`), IO (`IOField`, `tokenise`, `findTimes`, `prefixOSstream`),
mesh (`mappedPatch`, `patchToPatch`, `cyclic`, `syncTools`, `wallDist`), numerics
(`Matrix`, `simpleMatrix`, `Polynomial`, `cubicEqn`), fields (`volField`, `tmpField`,
`fieldExpression`), physics (`thermoMixture`, `rigidBodyDynamics`), parallel, etc.

### `bin/` highlights
`foamRunTutorials` (batch-run tutorials), `foamJob`/`foamMonitor` (background/monitoring),
`foamLog` (log parser → residuals), `foamCloneCase`/`foamMergeCase`/`foamUnMergeCase`,
`foamNew`/`foamNewApp`/`foamNewSolver`/`foamNewBC`/`foamNewFunctionObject`/`foamNewSource`
(scaffold from `etc/codeTemplates/`), `foamGet`/`foamEtcFile` (copy/locate dictionaries),
`foamInfo` (docs + tutorial examples for any name), `foamSearch`/`foamFind`/`foamTags`,
`foamExec`, `paraFoam`, `mpirunDebug`, plus the legacy-name wrappers listed in §1.

---

## 4. Case structure (`tutorials/`, `test/`, and any user case)

```
<case>/
├── 0/                     # initial & boundary conditions, one file per field
│   ├── U, p, T, k, epsilon, nut, alpha.water, ...
│   └── <field>            # FoamFile header + internalField + boundaryField { patch { type ...; value ...; } }
├── constant/              # time-independent data
│   ├── physicalProperties         # thermo/transport (v14 replacement for thermophysicalProperties)
│   ├── momentumTransport          # laminar | RAS { model kOmegaSST; ... } | LES { ... }
│   ├── g                       (buoyancy)      polyMesh/  (points, faces, owner, neighbour, boundary)
│   ├── polyMesh/  (or a triSurface + blockMeshDict / snappyHexMeshDict in system/)
│   ├── dynamicMeshDict, fvModels, fvConstraints, phaseProperties, turbulenceProperties, ...
│   └── <region>/…         # multi-region cases: constant/<region>/polyMesh
├── system/                # run control & numerics
│   ├── controlDict        # application/solver, start/stop, deltaT, writeControl, functions, libs
│   ├── fvSchemes          # ddtSchemes, gradSchemes, divSchemes, laplacianSchemes, interpolationSchemes, snGradSchemes, fluxRequired
│   ├── fvSolution         # solvers{}, algorithms (PIMPLE/PISO/SIMPLE), relaxationFactors, residualControl
│   ├── functions          # #includeFunc entries → function objects
│   ├── decomposeParDict, blockMeshDict, snappyHexMeshDict, setFieldsDict, createPatchDict, ...
│   └── <region>/…         # multi-region
├── Allrun / Allclean      # case drivers (209 tutorials have Allrun)
└── <time>/                # written results: <time>/<field>, <time>/uniform/time, postProcessing/
```

260 tutorial cases (`find tutorials -name controlDict`), organised **by solver module**
(`tutorials/incompressibleFluid/`, `tutorials/multiphaseEuler/`, `tutorials/fluid/`, …),
plus `tutorials/mesh/` (mesh-only), `tutorials/multiRegion/`, `tutorials/legacy/`
(cases for the legacy solvers) and `tutorials/resources/` (`blockMesh` dictionaries,
`geometry/` STL/OBJ, `thermoData/`).

Drivers at `tutorials/`:
| Script | Purpose |
|---|---|
| `Allrun` | run every case (sources `bin/tools/RunFunctions`) |
| `Allclean` | clean every case |
| `Alltest` | quick subset → `../tutorialsTest` (`-from`/`-to`) |
| `resources/` | geometry, blockMeshDicts, thermo tables |

---

## 5. `etc/` — environment and dictionary library

| Path | Purpose |
|---|---|
| `bashrc`, `cshrc` | entry points; set `WM_PROJECT=OpenFOAM`, `WM_PROJECT_VERSION=14`, `WM_COMPILER=Gcc`, `WM_COMPILER_TYPE=system`, `WM_PRECISION_OPTION=DP`, `WM_LABEL_SIZE=32`, `WM_COMPILE_OPTION=Opt`, `WM_MPLIB=SYSTEMOPENMPI`, `ParaView_TYPE=system`; call `config.sh/*` |
| `config.sh/` | `settings` (→ `WM_OPTIONS`, `FOAM_APPBIN`, `FOAM_LIBBIN`, `FOAM_ETC`, `FOAM_SRC`, `FOAM_TUTORIALS`, `FOAM_RUN`, `FOAM_USER_{APP,LIB}BIN`, `FOAM_SITE_*`, `FOAM_EXT_LIBBIN`, `PATH`/`LD_LIBRARY_PATH` handling), `compiler`, `mpi`, `paraview`, `scotch`, `metis`, `parMetis`, `zoltan`, `paraview`, `ensight`, `gperftools`, `aliases`, `bash_completion`, `unset`, `example/prefs.sh` (site prefs) |
| `config.csh/` | the csh equivalents |
| `caseDicts/annotated/` | 28 fully commented dictionary templates (`blockMeshDict`, `snappyHexMeshDict`, `decomposeParDict`, `setFieldsDict`, `createPatchDict`, `refineMeshDict`, `controlDict`-style, …) |
| `caseDicts/{functions,postProcessing}/` | ready-made function-object snippets grouped by area (fields, forces, graphs, mesh, multiphase, lagrangian, chemistry, combustion, control) |
| `caseDicts/fvModels/`, `fvConstraints/`, `solvers/`, `general/`, `mesh/`, `preProcessing/`, `surface/` | runnable snippets for models, constraints, solver settings, mesh ops |
| `codeTemplates/` | `foamNew*` skeletons: `app/`, `solver/`, `BC/`, `functionObject/`, `source/`, `dynamicCode/`, `plain/`, `foamScript/`, `foamCommentStyles/` |
| `templates/` | parameterised case generators: `axisymmetricJet`, `closedVolume`, `closedVolumeRotating`, `compressibleInflowOutflow`, `inflowOutflow`, `inflowOutflowRotating`, `nonConformalCHT`, `singleFluidCHT` |
| `cellModels` | cell-shape → faces/edges table (used by mesh tools) |
| `thermoData/` | `therm.dat` (JANAF/NASA polynomials) and `thermoData` |
| `paraFoam` | ParaView reader launcher helper |

Environment resolution: `FOAM_INST_DIR` (parent of `OpenFOAM-14`) → `WM_PROJECT_DIR`;
`WM_OPTIONS=${WM_ARCH}${WM_COMPILER}${WM_PRECISION_OPTION}${WM_LABEL_OPTION}${WM_COMPILE_OPTION}`
(here e.g. `linux64GccDPInt32Opt`); binaries in `platforms/$WM_OPTIONS/bin`, libraries
in `platforms/$WM_OPTIONS/lib`; user build tree `$HOME/OpenFOAM/$USER-14` with
`platforms/.../{bin,lib}` and `run/`. Third-party dir is auto-detected at
`$FOAM_INST_DIR/ThirdParty-14` — in this repo that is `thirdparty/`
(see the note in §7 about the path).

---

## 6. `wmake/` — the build system

```
wmake/
├── wmake, wclean, wcleanPlatform, wcleanLnIncludeAll, wmakeLnInclude, wmakeLnIncludeAll,
│   wdep, wrmdep, wrmo, wmakeCollect, wmakeFilesAndOptions, wmakePrintBuild, wmakeCheckPwd,
│   wmakeScheduler, wmakeSchedulerUptime        # bash entry scripts
├── scripts/    # AllwmakeParseArguments, makeFiles, makeOptions, makeTargetDir, wmakeFunctions, AllwmakeMpiLib
├── makefiles/  # general (master makefile), apps, files
├── rules/      # General/ (general, mplib*, C++/C rules, flex/bison, moc, version, transform)
│               # linux64Gcc/, linux64Clang/, linuxArm64Gcc/, linuxARM7Gcc/, linuxPPC64Gcc/,
│               # linuxPPC64leGcc/, linux64Icx/, linuxClang/, linuxGcc/, linuxIcx/ → c, c++, c++Opt, c++Debug, c++Prof, general
└── src/        # wmkdep.lex (dependency scanner) + dirToString.c → builds wmkdep
```

Conventions per buildable directory:

```
<dir>/Make/files     # list of .C files (+ LOCAL_INC/LOCAL_LIBS), then
                     #   LIB = $(FOAM_LIBBIN)/libX      → shared library
                     #   EXE = $(FOAM_APPBIN)/app       → executable
<dir>/Make/options   # EXE_INC (include dirs, usually */lnInclude), LIB_LIBS (-l…, -L…)
```

Out-of-tree objects: objects/deps of the OpenFOAM tree go to
`$WM_PROJECT_DIR/platforms/$WM_OPTIONS/…`; user code goes to `<dir>/Make/$WM_OPTIONS/`.
`wmakeLnInclude` creates the `lnInclude/` symlink farm so that `-I…/lnInclude`
works for both project and user code. Useful targets: `wmake libso`, `wmake -j`,
`wmake -all`, `wmake -s` (silent), `wmake -debug`, `wmake -update`…, and
`wmakeCheckPwd` verifying `$WM_PROJECT_DIR`.

---

## 7. `thirdparty/` (ThirdParty-14)

```
thirdparty/
├── Allwmake, Allclean
├── makeCmake, makeGcc, makeLLVM, makeGperftools, makeMesa, makeParaView   # optional source builds
├── scotch_7.0.12/     # bundled (P)Scotch 7.0.12 sources      (24 MB)
├── Zoltan-3.90/       # bundled Zoltan 3.90 sources           (25 MB)
├── ParaView-5.1{0.1,1.2,2.1,3.3}.patch   # patches applied by makeParaView
├── etc/tools/         # ThirdPartyFunctions, ParaViewFunctions
├── etc/wmakeFiles/    # scotch, libccmio wmake rule fragments
├── COPYING, README.org   # what is bundled vs. downloaded (MPI, METIS, ParMETIS, CGAL, …)
└── (platforms/ after building: cmake, gcc, openmpi, ParaView, …)
```

Note: upstream expects this tree next to the project as `../ThirdParty-14`. Here it
lives in `thirdparty/` (content is the unmodified `ThirdParty-14` archive); point
`WM_THIRD_PARTY_DIR` at it, or symlink `ThirdParty-14 -> thirdparty`, before
`source etc/bashrc`.

---

## 8. Counting / naming rules worth remembering

* **Two naming conventions for models**: header-only, run-time-selectable classes live
  in directories named after the class (`fixedValue/`, `kOmegaSST/`), one `.C` + `.H`
  pair each, registered through `make*` headers (`makeMomentumTransportModel.H`,
  `makeFvPatchField.H`, `addToRunTimeSelectionTable`).
* **One directory ≈ one class** in `src/` (usually `<Class>/<Class>.C`, `<Class>.H`,
  `<Class>IO.C`, `<Class>Fwd.H`); collections add an `Allwmake`.
* **`FoamFile` header** in every dictionary/dictionary-like data file:
  `format` (`ascii`/`binary`), `class` (`dictionary`, `volVectorField`, `labelList`, …),
  `location`, `object` (plus optional `version`, `note`).
* **Run-time selection** is what makes a case portable: `controlDict`/`fvSolution`/
  `fvSchemes` only name models (`RAS { model kOmegaSST; }`, `type inletOutlet;`,
  `solver incompressibleFluid;`), and the corresponding library must be listed in
  `libs (...)` or linked.
* **`#includeFunc`/`#include`/`#includeEtc`** pull the snippets from
  `etc/caseDicts/**` into a case (`#includeFunc patchAverage(...)` in `system/functions`;
  `#includeEtc caseDicts/setConstraintTypes`).
* Scale of the tree: **9,322 `.C`/`.H` files, ~1.68 M lines**, **162 library targets**,
  **279 executables**, **24 solver modules**, **125 test programs**, **260 tutorial
  cases**, **85+ derived finite-volume BCs**, ~**120 fvModels/fvConstraints** classes,
  ~**150 function objects**.

---

## 9. Reading order for the GUI/next steps

1. `etc/bashrc` + `etc/config.sh/settings` → what the environment produces.
2. `applications/solvers/foamRun/foamRun.C` + `src/finiteVolume/solver/solver.{C,H}`
   → how any solver is invoked (`solver` entry, modules are `.so` libraries).
3. One module end-to-end, e.g. `applications/modules/incompressibleVoF/`.
4. `src/finiteVolume/fields/fvPatchFields/` → the BC catalogue a GUI must offer.
5. `src/fvModels/`, `src/fvConstraints/`, `src/functionObjects/` → options a GUI must
   expose (their `*.H` headers are the documentation; `bin/foamInfo <name>` prints it).
6. `etc/caseDicts/annotated/` → canonical, commented dictionary templates to generate.
7. `tutorials/<module>/<case>/` → validated example cases per solver.

Machine-readable companion: `docs/tree-OpenFOAM-14.txt` (`tree -L 3` of `OpenFOAM-14/`
and `thirdparty/`).
