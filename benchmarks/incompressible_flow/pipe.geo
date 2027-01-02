// A quarter of a pipe along x, 2 m long and 1 m in radius; the sizes come from mesh.size.
SetFactory("OpenCASCADE");
Cylinder(1) = {0, 0, 0, 2, 0, 0, 1, Pi / 2};
e = 1e-3;
Physical Volume("domain") = {1};
Physical Surface("inlet") = Surface In BoundingBox{-e, -e - 1, -e - 1, e, 1 + e, 1 + e};
Physical Surface("outlet") = Surface In BoundingBox{2 - e, -e - 1, -e - 1, 2 + e, 1 + e, 1 + e};
Physical Surface("low_y") = Surface In BoundingBox{-e, -e, -e - 1, 2 + e, e, 1 + e};
Physical Surface("low_z") = Surface In BoundingBox{-e, -e - 1, -e, 2 + e, 1 + e, e};
all() = Surface{:};
flat() = Surface In BoundingBox{-e, -e - 1, -e - 1, e, 1 + e, 1 + e};
flat() += Surface In BoundingBox{2 - e, -e - 1, -e - 1, 2 + e, 1 + e, 1 + e};
flat() += Surface In BoundingBox{-e, -e, -e - 1, 2 + e, e, 1 + e};
flat() += Surface In BoundingBox{-e, -e - 1, -e, 2 + e, 1 + e, e};
all() -= {flat()};
Physical Surface("wall") = {all()};
