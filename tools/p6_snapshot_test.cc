#include "protocol/P6Snapshot.hh"
#include <vector>
int main(){
    cc::snapshot::Writer w("test",2,1,false);
    std::vector<int> values(10000,7);
    w.collection("bounded",values,256,[&](int v){w.row("{\"value\":"+std::to_string(v)+"}");});
    std::vector<int> empty;
    w.collection("empty",empty,256,[&](int){});
}
