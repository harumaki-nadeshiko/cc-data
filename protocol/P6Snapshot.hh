#pragma once
#include <fstream>
#include <cstdlib>
#include <string>
#include <cstdio>
#include <chrono>
namespace cc { namespace snapshot {
class Writer {
    std::ofstream out;
  public:
    Writer(const char *role,int node,int socket,bool final) {
        const char *dir=std::getenv("P6_SNAPSHOT_DIR");if(!dir)return;
        out.open(std::string(dir)+"/snapshot-"+role+"-"+std::to_string(node)+"-"+std::to_string(socket)+(final?"-final":"-barrier")+".jsonl");
    }
    explicit operator bool() const {return bool(out);}
    void metadata(uint64_t tick){
        const auto wall=std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::system_clock::now().time_since_epoch()).count();
        out<<"{\"record\":\"capture\",\"wall_us\":"<<wall<<",\"tick\":"<<tick<<",\"atomic_barrier_cut\":false}\n";
    }
    void row(const std::string &json){out<<json;if(json.empty()||json.back()!='\n')out<<'\n';}
    template<class C,class F> void collection(const char *name,const C &c,size_t cap,F emit) {
        size_t n=0;for(const auto &x:c){if(n==cap)break;emit(x);++n;}
        out<<"{\"collection\":\""<<name<<"\",\"total\":"<<c.size()<<",\"emitted\":"<<n<<",\"truncated\":"<<(c.size()-n)<<"}\n";
    }
};
inline bool requested(int node){
    const char *d=std::getenv("P6_SNAPSHOT_DIR");if(!d)return false;
    return bool(std::ifstream(std::string(d)+"/snapshot.request-"+std::to_string(node)));
}
inline bool finalRequested(int node){
    const char *d=std::getenv("P6_SNAPSHOT_DIR");if(!d)return false;
    return bool(std::ifstream(std::string(d)+"/snapshot.final-"+std::to_string(node)));
}
inline std::string field(const char *k,uint64_t v){return std::string("\"")+k+"\":"+std::to_string(v);}
} }
