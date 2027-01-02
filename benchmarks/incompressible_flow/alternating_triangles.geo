// The square (-0.5, 0.5)^2 m, as squares cut into right triangles that lean one way and the other in turn.
// Transfinite Surface takes the number of squares from the edges, which `mesh.size` divides.
Point(1) = {-0.5, -0.5, 0};
Point(2) = {0.5, -0.5, 0};
Point(3) = {0.5, 0.5, 0};
Point(4) = {-0.5, 0.5, 0};
Line(1) = {1, 2};
Line(2) = {2, 3};
Line(3) = {3, 4};
Line(4) = {4, 1};
Curve Loop(1) = {1, 2, 3, 4};
Plane Surface(1) = {1};
Transfinite Surface{1} Alternate;
Physical Surface("domain") = {1};
Physical Curve("ymin") = {1};
Physical Curve("xmax") = {2};
Physical Curve("ymax") = {3};
Physical Curve("xmin") = {4};
