// The square of the Kovasznay benchmark in quadrilaterals; the sizes come from mesh.size.
Point(1) = {-0.5, -0.5, 0, 1};
Point(2) = {0.5, -0.5, 0, 1};
Point(3) = {0.5, 0.5, 0, 1};
Point(4) = {-0.5, 0.5, 0, 1};
Line(1) = {1, 2};
Line(2) = {2, 3};
Line(3) = {3, 4};
Line(4) = {4, 1};
Curve Loop(1) = {1, 2, 3, 4};
Plane Surface(1) = {1};
Recombine Surface {1};
Physical Curve("ymin") = {1};
Physical Curve("xmax") = {2};
Physical Curve("ymax") = {3};
Physical Curve("xmin") = {4};
Physical Surface("domain") = {1};
