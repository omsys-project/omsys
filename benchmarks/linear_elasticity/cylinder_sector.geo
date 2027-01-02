// A sector of 30 degrees of a cylinder wall, from the x axis; the sizes come from mesh.size.
Point(1) = {0, 0, 0};
Point(2) = {0.1, 0, 0};
Point(3) = {0.2, 0, 0};
Point(4) = {0.2*Cos(Pi/6), 0.2*Sin(Pi/6), 0};
Point(5) = {0.1*Cos(Pi/6), 0.1*Sin(Pi/6), 0};
Line(1) = {2, 3};
Circle(2) = {3, 1, 4};
Line(3) = {4, 5};
Circle(4) = {5, 1, 2};
Curve Loop(1) = {1, 2, 3, 4};
Plane Surface(1) = {1};
Physical Surface("wall") = {1};
Physical Curve("along_x") = {1};
Physical Curve("outside") = {2};
Physical Curve("inclined") = {3};
Physical Curve("inside") = {4};
