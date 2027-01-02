// The unit cube in rows of cubes, as many along each edge as `mesh.size` gives.
SetFactory("OpenCASCADE");
Box(1) = {0, 0, 0, 1, 1, 1};
Transfinite Surface {1, 2, 3, 4, 5, 6};
Recombine Surface {1, 2, 3, 4, 5, 6};
Transfinite Volume {1};
Physical Surface("sides") = {1, 2, 3, 4, 5, 6};
Physical Volume("domain") = {1};
