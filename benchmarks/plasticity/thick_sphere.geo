// An octant of a thick spherical shell; the sizes come from mesh.size.
SetFactory("OpenCASCADE");
Sphere(1) = {0, 0, 0, 0.2, 0, Pi/2, Pi/2};
Sphere(2) = {0, 0, 0, 0.1, 0, Pi/2, Pi/2};
BooleanDifference(3) = { Volume{1}; Delete; }{ Volume{2}; Delete; };
e = 1e-5;
x0[] = Surface In BoundingBox {-e, -e, -e, e, 0.2 + e, 0.2 + e};
y0[] = Surface In BoundingBox {-e, -e, -e, 0.2 + e, e, 0.2 + e};
z0[] = Surface In BoundingBox {-e, -e, -e, 0.2 + e, 0.2 + e, e};
in[] = Surface In BoundingBox {-e, -e, -e, 0.1 + e, 0.1 + e, 0.1 + e};
Physical Volume("domain") = {3};
Physical Surface("x0") = {x0[]};
Physical Surface("y0") = {y0[]};
Physical Surface("z0") = {z0[]};
Physical Surface("inside") = {in[]};
Mesh.ElementOrder = 2;
