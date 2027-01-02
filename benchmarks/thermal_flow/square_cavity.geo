// A unit square with a mesh node at each of the two points with a published velocity.
Point(1)={0,0,0};
Point(2)={1,0,0};
Point(3)={1,1,0};
Point(4)={0,1,0};
Point(5)={0.5,0.823,0};
Point(6)={0.119,0.5,0};
Line(1)={1,2};
Line(2)={2,3};
Line(3)={3,4};
Line(4)={4,1};
Curve Loop(1)={1,2,3,4};
Plane Surface(1)={1};
Point{5,6} In Surface{1};
Physical Surface("air")={1};
Physical Curve("bottom")={1};
Physical Curve("cold")={2};
Physical Curve("top")={3};
Physical Curve("warm")={4};
