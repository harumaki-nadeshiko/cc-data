// Closed TC260/264 evidence: bounded readers, disk-backed active state, no DAG.
// Build in ubcc-dev:ubuntu20.04. Use the stable C ABIs of the runtime libraries;
// the standard image deliberately has these libraries without development headers.
#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <functional>
#include <iostream>
#include <iomanip>
#include <list>
#include <map>
#include <memory>
#include <queue>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <sys/resource.h>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>
#include <unistd.h>

extern "C" {
struct ZSTD_DCtx_s;
struct ZSTD_inBuffer { const void *src; size_t size, pos; };
struct ZSTD_outBuffer { void *dst; size_t size, pos; };
ZSTD_DCtx_s *ZSTD_createDStream();
size_t ZSTD_initDStream(ZSTD_DCtx_s *);
size_t ZSTD_decompressStream(ZSTD_DCtx_s *, ZSTD_outBuffer *, ZSTD_inBuffer *);
size_t ZSTD_freeDStream(ZSTD_DCtx_s *);
unsigned ZSTD_isError(size_t);
const char *ZSTD_getErrorName(size_t);
struct evp_md_ctx_st;
struct evp_md_st;
evp_md_ctx_st *EVP_MD_CTX_new();
void EVP_MD_CTX_free(evp_md_ctx_st *);
const evp_md_st *EVP_sha256();
int EVP_DigestInit_ex(evp_md_ctx_st *, const evp_md_st *, void *);
int EVP_DigestUpdate(evp_md_ctx_st *, const void *, size_t);
int EVP_DigestFinal_ex(evp_md_ctx_st *, unsigned char *, unsigned int *);
struct sqlite3;
struct sqlite3_stmt;
int sqlite3_open(const char *, sqlite3 **);
int sqlite3_close(sqlite3 *);
const char *sqlite3_errmsg(sqlite3 *);
int sqlite3_exec(sqlite3 *, const char *, void *, void *, char **);
int sqlite3_prepare_v2(sqlite3 *, const char *, int, sqlite3_stmt **, const char **);
int sqlite3_step(sqlite3_stmt *);
int sqlite3_reset(sqlite3_stmt *);
int sqlite3_finalize(sqlite3_stmt *);
int sqlite3_bind_text(sqlite3_stmt *, int, const char *, int, void (*)(void *));
int sqlite3_bind_blob(sqlite3_stmt *, int, const void *, int, void (*)(void *));
int sqlite3_bind_int64(sqlite3_stmt *, int, long long);
const unsigned char *sqlite3_column_text(sqlite3_stmt *, int);
const void *sqlite3_column_blob(sqlite3_stmt *, int);
int sqlite3_column_bytes(sqlite3_stmt *, int);
long long sqlite3_column_int64(sqlite3_stmt *, int);
}

using S = std::string;
using Fields = std::map<S, S>;
using Pos = std::pair<int64_t, int64_t>;
struct Invalid : std::runtime_error { using std::runtime_error::runtime_error; };
struct Tooling : std::runtime_error { using std::runtime_error::runtime_error; };
static void need(bool b, const S &s) { if (!b) throw Invalid(s); }
static int64_t num(const S &s) {
    size_t n = 0;
    try { auto v = std::stoll(s, &n, s.find("0x") != S::npos ? 16 : 10);
        need(n == s.size(), "invalid integer: " + s); return v;
    } catch (const std::invalid_argument &) { throw Invalid("invalid integer: " + s); }
      catch (const std::out_of_range &) { throw Invalid("integer out of range: " + s); }
}
static const S &get(const Fields &e, const S &k) {
    auto i = e.find(k); if (i == e.end()) throw Invalid("missing field " + k); return i->second;
}
static S opt(const Fields &e, const S &k, const S &d = "") {
    auto i = e.find(k); return i == e.end() ? d : i->second;
}
static int64_t number(const Fields &e, const S &k) { return num(get(e, k)); }
static Pos pos(const Fields &e) { return {number(e, "tick"), number(e, "eventSeq")}; }
static S json(const S &s) {
    S r = "\""; for (unsigned char c : s) {
        if (c == '"' || c == '\\') { r += '\\'; r += c; }
        else if (c < 32) { char b[8]; snprintf(b, sizeof b, "\\u%04x", c); r += b; }
        else r += c;
    } return r + '"';
}
static std::vector<S> split(const S &s, char sep = ',') {
    std::vector<S> v; size_t a = 0;
    if (s.empty() || s == "none" || s == "-" ) return v;
    do { size_t b = s.find(sep, a); v.push_back(s.substr(a, b - a));
        if (b == S::npos) break;
        a = b + 1;
    } while (true); return v;
}
static std::set<S> csv(const S &s) { auto v = split(s); return {v.begin(), v.end()}; }
static S stream(const Fields &e) {
    S s; for (auto k : {"session", "node", "cpu", "contextGeneration"}) {
        const S &v = get(e, k); need(v != "" && v != "unknown" && v != "-", "incomplete stream identity");
        s += v + ':';
    } return s;
}
static Fields fields(const S &line) {
    Fields e;
    // Same identifier=value token grammar (and last-value-wins) as fields().
    for (size_t i = 0; i < line.size();) {
        if (!(std::isalpha((unsigned char)line[i]) || line[i] == '_')) { ++i; continue; }
        size_t a = i++;
        while (i < line.size() && (std::isalnum((unsigned char)line[i]) || line[i] == '_')) ++i;
        if (i == line.size() || line[i] != '=') continue;
        size_t b = i++, c = i;
        while (i < line.size() && !std::isspace((unsigned char)line[i])) ++i;
        if (i != c) {
            S name=line.substr(a,b-a);
            // No token split/allocation per cumulative snapshot member.
            // The prefix fast path below owns the original serialized bytes.
            if(name!="accesses")e[std::move(name)]=line.substr(c,i-c);
        }
    } return e;
}
static S tag(const S &s) {
    S result; size_t a = 0;
    while ((a = s.find('[', a)) != S::npos) {
        size_t b = s.find(']', ++a); if (b == S::npos) break;
        bool ok = b > a && s[a] >= 'A' && s[a] <= 'Z';
        for (size_t i = a; ok && i < b; ++i)
            ok = (s[i] >= 'A' && s[i] <= 'Z') || std::isdigit((unsigned char)s[i]) || s[i] == '_' || s[i] == '-';
        if (ok) result = s.substr(a, b - a);
        a = b + 1;
    } return result;
}
static std::string_view token(const S &line,const S &name){
    size_t at=line.find(name+'=');
    if(at==S::npos)throw Invalid("missing field "+name);
    at+=name.size()+1;size_t end=line.find_first_of(" \t\r\n",at);
    return std::string_view(line.data()+at,(end==S::npos?line.size():end)-at);
}

struct DB {
    sqlite3 *p = nullptr;
    explicit DB(const S &path) {
        if (sqlite3_open(path.c_str(), &p)) throw Tooling("sqlite open " + path);
        exec("PRAGMA journal_mode=OFF; PRAGMA synchronous=OFF; PRAGMA temp_store=FILE;"
             "PRAGMA cache_size=-4096; PRAGMA mmap_size=0; BEGIN;");
    }
    ~DB() { if (p) sqlite3_close(p); }
    void check(int rc) { if (rc != 0 && rc != 100 && rc != 101) throw Tooling(sqlite3_errmsg(p)); }
    void exec(const S &s) { check(sqlite3_exec(p, s.c_str(), nullptr, nullptr, nullptr)); }
};
struct Query {
    DB &db; sqlite3_stmt *p = nullptr;
    Query(DB &d, const S &s) : db(d) { db.check(sqlite3_prepare_v2(db.p, s.c_str(), -1, &p, nullptr)); }
    ~Query() { sqlite3_finalize(p); }
    void text(int n, const S &s) { db.check(sqlite3_bind_text(p, n, s.data(), s.size(), (void(*)(void*))-1)); }
    void blob(int n, const S &s) { db.check(sqlite3_bind_blob(p, n, s.data(), s.size(), (void(*)(void*))-1)); }
    void integer(int n, int64_t i) { db.check(sqlite3_bind_int64(p, n, i)); }
    bool step() { int r = sqlite3_step(p); db.check(r); return r == 100; }
    void reset() { db.check(sqlite3_reset(p)); }
    S text(int n) { const auto *s = sqlite3_column_text(p, n); return s ? (const char *)s : ""; }
    S blob(int n) { const auto *s = (const char *)sqlite3_column_blob(p, n); return s ? S(s, sqlite3_column_bytes(p,n)) : S(); }
    int64_t integer(int n) { return sqlite3_column_int64(p,n); }
};

// All histories are exact on disk; only the bounded write-back working set is
// in RAM. The schema is private scratch, not a replacement evidence format.
static void pack(S &s, const S &v) { uint64_t n = v.size(); s.append((char*)&n,8); s += v; }
static S unpack(const S &s, size_t &i) {
    if (i + 8 > s.size()) throw Tooling("corrupt private spill");
    uint64_t n; memcpy(&n,s.data()+i,8); i += 8;
    if (n > s.size()-i) throw Tooling("corrupt private spill length");
    S v = s.substr(i,n); i += n; return v;
}
static S encode(const Fields &e) { S s; for (const auto &v:e) { pack(s,v.first); pack(s,v.second); } return s; }
static Fields decode(const S &s) { Fields e; size_t i=0; while (i<s.size()) { S k=unpack(s,i); e[k]=unpack(s,i); } return e; }
struct Child { std::vector<Fields> events; };
struct Access {
    Fields arch;
    std::map<S, Child> children;
    std::vector<Fields> injections;
    bool selected = false;
    bool backwards()const{
        for(auto &c:children){const Fields *r=nullptr,*end=nullptr;
            for(auto &e:c.second.events){if(get(e,"phase")=="REGISTER")r=&e;
                else if(get(e,"phase")=="COMPLETE"||get(e,"phase")=="CANCEL")end=&e;}
            if(r&&end&&pos(*r)>pos(*end))return true;
        }return false;
    }
    S encode() const {
        Fields e{{"arch",::encode(arch)}, {"selected",selected?"1":"0"}};
        for (auto &c:children) { S v; for (auto &x:c.second.events) pack(v,::encode(x)); e["c"+c.first]=v; }
        S v; for (auto &x:injections) pack(v,::encode(x)); e["injections"]=v; return ::encode(e);
    }
    static Access decode(const S &s) {
        Access a; for (auto &v : ::decode(s)) {
            if (v.first=="arch") a.arch=::decode(v.second);
            else if(v.first=="selected") a.selected=v.second=="1";
            else { std::vector<Fields> ev; size_t i=0; while(i<v.second.size()) ev.push_back(::decode(unpack(v.second,i)));
                if(v.first=="injections") a.injections=std::move(ev);
                else a.children[v.first.substr(1)].events=std::move(ev);
            }
        } return a;
    }
};
struct Summary {
    S home, line, kind;
    bool acquire=false, present=false, selected=false;
    uint32_t errors=0, delayed=0;
    Pos latest={-1,-1};
};
enum { NoChildren=1, BadEnd=2, BadReg=4, BadProof=8, BadOrder=16, BadIds=32 };
static Summary summarize(const Access &a) {
    Summary s; s.present=!a.arch.empty(); s.selected=a.selected;
    if(s.present) { s.home=opt(a.arch,"home"); s.line=opt(a.arch,"line"); s.kind=opt(a.arch,"kind"); s.acquire=opt(a.arch,"acquire")=="1"; }
    std::set<S> ids;
    if(a.children.empty()) s.errors|=NoChildren;
    for(auto &c:a.children) {
        const Fields *reg=nullptr,*end=nullptr; int nr=0,ne=0;
        for(auto &e:c.second.events) {
            if(get(e,"phase")=="REGISTER") { reg=&e; ++nr; }
            else if(get(e,"phase")=="COMPLETE" || get(e,"phase")=="CANCEL") {end=&e;++ne;}
        }
        if(ne!=1) s.errors|=BadEnd;
        if(nr!=1) s.errors|=BadReg;
        if(end) {
            ids.insert(get(*end,"childId")); s.latest=std::max(s.latest,pos(*end));
            S proof=opt(*end,"proof");
            static const std::set<S> proofs={"ClearAck","InvalidateAck","InstallAck","PublicationAck","AtomicResultAck","LoadComplete","StoreVisible"};
            if(!((get(*end,"phase")=="CANCEL" && proof=="Squash") || (get(*end,"phase")=="COMPLETE" && proofs.count(proof)))) s.errors|=BadProof;
            if(reg && !(pos(*reg)<pos(*end))) s.errors|=BadOrder;
            bool injected=opt(*end,"injected")=="1" && num(opt(*end,"delayTicks","0"))>0;
            // Per-round injection matching is done when aggregating a fence.
            if(injected && get(*end,"phase")=="COMPLETE") {
                S k=get(*end,"kind");
                s.delayed |= k=="publication"?1:k=="invalidate"?2:k=="clear"?4:k=="install"?8:0;
            }
        }
    }
    if(s.present && (!a.arch.count("children")||csv(opt(a.arch,"children"))!=ids)) s.errors|=BadIds;
    return s;
}
static S encodeSummary(const Summary &s) {
    return encode({{"home",s.home},{"line",s.line},{"kind",s.kind},{"acquire",s.acquire?"1":"0"},
        {"present",s.present?"1":"0"},{"selected",s.selected?"1":"0"},
        {"errors",std::to_string(s.errors)},{"delayed",std::to_string(s.delayed)},
        {"tick",std::to_string(s.latest.first)},{"eventSeq",std::to_string(s.latest.second)}});
}
static Summary decodeSummary(const S &b) {
    Fields e=decode(b); Summary s; s.home=e["home"];s.line=e["line"];s.kind=e["kind"];
    s.acquire=e["acquire"]=="1";s.present=e["present"]=="1";s.selected=e["selected"]=="1";
    s.errors=num(e["errors"]);s.delayed=num(e["delayed"]);s.latest=pos(e); return s;
}

struct Store {
    DB &db;
    struct Entry { Access a; std::list<S>::iterator it; size_t bytes; };
    std::unordered_map<S,Entry> cache;
    std::list<S> lru;
    size_t used=0,cap,spills=0;
    Query read,write;
    Store(DB &d,size_t c):db(d),cap(c),read(d,"SELECT state,selected FROM access WHERE aid=?"),
        write(d,"INSERT OR REPLACE INTO access VALUES(?,?,?,?,?,?,?,?,?,?)") {
    }
    void save(const S &aid, Access &a) {
        const Fields *e=&a.arch;
        if(e->empty() && !a.children.empty()) e=&a.children.begin()->second.events[0];
        if(e->empty() && !a.injections.empty()) e=&a.injections[0];
        write.text(1,aid);write.text(2,stream(*e));write.integer(3,number(*e,"orderSeq"));
        write.text(4,opt(*e,"targetNode"));write.text(5,opt(*e,"kind"));
        write.integer(6,!a.arch.empty());write.blob(7,a.encode());write.blob(8,encodeSummary(summarize(a)));
        write.integer(9,a.selected);write.integer(10,a.backwards());write.step();write.reset(); ++spills;
    }
    Access load(const S &aid) {
        read.text(1,aid); Access a; if(read.step()) {a=Access::decode(read.blob(0));a.selected|=read.integer(1)!=0;} read.reset(); return a;
    }
    void flush() {
        for(auto &v:cache) save(v.first,v.second.a);
        cache.clear();lru.clear();used=0;
    }
    void mutate(const Fields &e,const std::function<void(Access&)> &fn) {
        S aid=stream(e)+get(e,"orderSeq");
        auto i=cache.find(aid);
        if(i==cache.end()) {
            Access a=load(aid);size_t bytes=a.encode().size()*3+1024;
            while(!lru.empty() && used+bytes>cap) {
                S old=lru.back();auto j=cache.find(old);save(old,j->second.a);used-=j->second.bytes;cache.erase(j);lru.pop_back();
            }
            lru.push_front(aid); i=cache.emplace(aid,Entry{std::move(a),lru.begin(),bytes}).first;used+=bytes;
        } else lru.splice(lru.begin(),lru,i->second.it);
        fn(i->second.a);
        size_t bytes=i->second.a.encode().size()*3+1024;used-=i->second.bytes;i->second.bytes=bytes;used+=bytes;
        if(used>cap) flush();
    }
};

// Receipts describe completed work, never a timer-only heartbeat. Publish to
// the runner's path AND the standalone measurement path, atomically.
struct Progress {
    S local, shared, phase="streaming-decode";
    uint64_t bytes=0, inputBytes=0, events=0, fences=0, members=0, spills=0;
    double published=-1;
    explicit Progress(const S &scratch):local(scratch+"/../progress.json") {
        if(const char *p=std::getenv("EP_CHECKER_PROGRESS"))shared=p;
    }
    void publish(bool force=false) {
        double now=std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
        if(!force && now-published<1)return;
        std::ostringstream text;
        text<<std::setprecision(17)<<"{\"phase\":"<<json(phase)<<",\"monotonic\":"<<now
            <<",\"count\":"<<bytes+events<<",\"decoded_bytes\":"<<bytes<<",\"input_bytes\":"<<inputBytes
            <<",\"events\":"<<events<<",\"fences\":"<<fences<<",\"members\":"<<members<<",\"spills\":"<<spills<<"}\n";
        for(const auto &path:std::set<S>{local,shared}) {
            if(path.empty())continue;
            S tmp=path+"."+std::to_string(getpid())+".tmp";
            { std::ofstream out(tmp);out<<text.str();out.close();if(!out)throw Tooling("progress disk full"); }
            if(std::rename(tmp.c_str(),path.c_str()))throw Tooling("cannot publish progress "+path);
        }
        published=now;
    }
    void stage(const S &name){phase=name;publish(true);}
};

struct Source {
    S path,expectedSha;
    uint64_t expectedBytes=0,total=0,records=0;
    std::ifstream file;
    bool compressed=false,eof=false,finished=false;
    ZSTD_DCtx_s *z=nullptr;
    evp_md_ctx_st *hash=nullptr;
    std::vector<char> input,output;
    ZSTD_inBuffer in{nullptr,0,0};
    size_t at=0,end=0,remaining=1;
    S line;
    Progress &progress;
    explicit Source(S p,S sha,uint64_t bytes,Progress &pr):path(std::move(p)),expectedSha(std::move(sha)),expectedBytes(bytes),file(path,std::ios::binary),input(1<<17),output(1<<17),progress(pr) {
        if(!file) throw Tooling("missing source "+path);
        compressed=path.size()>4 && path.substr(path.size()-4)==".zst";
        hash=EVP_MD_CTX_new();if(!hash || !EVP_DigestInit_ex(hash,EVP_sha256(),nullptr)) throw Tooling("SHA256 allocation");
        if(compressed) {z=ZSTD_createDStream();if(!z) throw Tooling("zstd allocation");check(ZSTD_initDStream(z));}
    }
    ~Source(){if(z)ZSTD_freeDStream(z);if(hash)EVP_MD_CTX_free(hash);}
    void release(){
        if(z){ZSTD_freeDStream(z);z=nullptr;}
        if(hash){EVP_MD_CTX_free(hash);hash=nullptr;}
        std::vector<char>().swap(input);std::vector<char>().swap(output);
        file.close();S().swap(line);
    }
    void check(size_t r){if(ZSTD_isError(r))throw Tooling("invalid/truncated zstd "+path+": "+ZSTD_getErrorName(r));}
    bool block() {
        if(eof)return false;
        at=end=0;
        if(!compressed){ file.read(output.data(),output.size());end=file.gcount();progress.inputBytes+=end;if(!end)eof=true; }
        else {
            while(!end) {
                if(in.pos==in.size){file.read(input.data(),input.size());in={input.data(),size_t(file.gcount()),0};
                    progress.inputBytes+=in.size;if(in.size)progress.publish();
                    if(!in.size){needFrame();eof=true;break;}}
                ZSTD_outBuffer out{output.data(),output.size(),0};
                remaining=ZSTD_decompressStream(z,&out,&in);check(remaining);end=out.pos;
            }
        }
        if(end){total+=end;if(!EVP_DigestUpdate(hash,output.data(),end))throw Tooling("SHA256 update");
            progress.bytes+=end;progress.publish();}
        return end;
    }
    void needFrame(){if(remaining)throw Tooling("incomplete zstd frame "+path+" decoded_bytes="+std::to_string(total));}
    bool nextLine() {
        line.clear();
        while(at<end || block()){
            const char *p=output.data()+at; const void *q=memchr(p,'\n',end-at);
            size_t n=q?(const char*)q-p:end-at;
            if(line.size()+n>4*1024*1024) throw Invalid("FAIL_OBSERVATION: truncated authoritative evidence (physical line >4 MiB) "+path);
            line.append(p,n);at+=n+(q?1:0);
            if(q){++records;return true;}
        }
        if(!line.empty()){++records;return true;}finish();return false;
    }
    void finish(){
        if(finished)return;
        unsigned char b[32];unsigned n=0;EVP_DigestFinal_ex(hash,b,&n);S digest;
        for(unsigned i=0;i<n;++i){char x[3];snprintf(x,3,"%02x",b[i]);digest+=x;}
        if(!expectedSha.empty() && (digest!=expectedSha || total!=expectedBytes))
            throw Tooling("archive SHA256/size mismatch "+path+" decoded_bytes="+std::to_string(total));
        finished=true;release();
    }
    void drain(){if(finished)return;at=end;while(block())at=end;finish();}
};

static Fields fenceFields(const S &line){
    Fields e=fields(line);
    size_t a=line.find("accesses=");
    if(a!=S::npos){a+=9;size_t b=line.find_first_of(" \t\r\n",a);e["accesses"]=line.substr(a,b-a);}
    return e;
}

struct Fence {
    std::vector<Fields> events;
    Fields begin,snapshot,scope;
    int64_t chunks=0,index=0,total=0,members=0,expected=0,matched=0;
    bool chunked=false,complete=false,unordered=false;
    std::unique_ptr<Query> cursor;
    std::unique_ptr<std::ifstream> memberFile;
    uint64_t expectedBytes=0,matchedBytes=0;
    S memberPath;
    S encode()const{
        Fields e{{"begin",::encode(begin)},{"snapshot",::encode(snapshot)},{"scope",::encode(scope)},
            {"chunks",std::to_string(chunks)},{"index",std::to_string(index)},{"total",std::to_string(total)},
            {"members",std::to_string(members)},{"expected",std::to_string(expected)},{"matched",std::to_string(matched)},
            {"expectedBytes",std::to_string(expectedBytes)},{"matchedBytes",std::to_string(matchedBytes)},
            {"chunked",chunked?"1":"0"},{"complete",complete?"1":"0"},{"unordered",unordered?"1":"0"},{"memberPath",memberPath}};
        S data;for(auto &v:events)pack(data,::encode(v));e["events"]=data;return ::encode(e);
    }
    static Fence decode(const S &s){
        Fields e=::decode(s);Fence f;f.begin=::decode(e["begin"]);f.snapshot=::decode(e["snapshot"]);f.scope=::decode(e["scope"]);
        f.chunks=num(e["chunks"]);f.index=num(e["index"]);f.total=num(e["total"]);f.members=num(e["members"]);
        f.expected=num(e["expected"]);f.matched=num(e["matched"]);f.expectedBytes=num(e["expectedBytes"]);f.matchedBytes=num(e["matchedBytes"]);
        f.chunked=e["chunked"]=="1";f.complete=e["complete"]=="1";f.unordered=e["unordered"]=="1";f.memberPath=e["memberPath"];
        size_t at=0;while(at<e["events"].size())f.events.push_back(::decode(unpack(e["events"],at)));
        if(!f.complete&&!f.memberPath.empty()){
            f.memberFile.reset(new std::ifstream(f.memberPath,std::ios::binary));
            f.memberFile->seekg(f.matchedBytes);if(!*f.memberFile)throw Tooling("cannot reload active fence spill");
        }return f;
    }
};

struct Aggregate {
    int64_t cut=-1,count=0;
    uint32_t errors=0,delayed=0;
    bool acquire=false,installComplete=false;
    std::set<S> homes,kinds,storeLines;
    std::map<S,Pos> latest;
    S memberPath;
    uint64_t memberBytes=0;
};

struct Checker {
    DB db; Store store;
    int tc,nodes,sockets,threads,rounds;
    S domain,variant;
    bool measuredScope=false,tagged=false;
    uint64_t fencesDone=0,membersDone=0,eventsDone=0;
    std::map<S,Fence> fences;
    uint64_t seenCount=0;
    std::map<S,std::multiset<S>> prechecks;
    std::map<S,S> aliasesCache;
    // Prefix summaries, not histories. This cache is optional: eviction or an
    // out-of-order update simply falls back to the exact disk range scan.
    std::map<S,Aggregate> prefixes;
    S scratch;
    uint64_t prefixSerial=0;
    Progress &receipt;
    Query aliasRead,aliasWrite;
    std::ofstream metadata;
    Checker(const S &scratch,const S &meta,size_t cap,int t,int n,int so,int th,int ro,S d,S v,Progress &pr):
        db(scratch+"/active.db"),store(init(db),cap),tc(t),nodes(n),sockets(so),threads(th),rounds(ro),domain(std::move(d)),variant(std::move(v)),
        scratch(scratch),receipt(pr),aliasRead(db,"SELECT identity FROM aliases WHERE sid=?"),aliasWrite(db,"INSERT OR REPLACE INTO aliases VALUES(?,?)"),metadata(meta) {
        if(!metadata)throw Tooling("cannot write metadata "+meta);
    }
    void progress(){
        if(eventsDone%65536)return;
        receipt.events=eventsDone;receipt.fences=fencesDone;receipt.members=membersDone;receipt.spills=store.spills;
        receipt.publish();
    }
    static DB &init(DB &db){
        db.exec("CREATE TABLE access(aid TEXT PRIMARY KEY,stream TEXT,seq INTEGER,target TEXT,kind TEXT,present INTEGER,state BLOB,summary BLOB,selected INTEGER,backwards INTEGER);"
            "CREATE INDEX access_order ON access(stream,present,seq,aid);"
            "CREATE TABLE aliases(sid TEXT PRIMARY KEY,identity TEXT);"
            "CREATE TABLE fence_ids(fid TEXT PRIMARY KEY,state BLOB);"
            "CREATE TABLE cuts(identity TEXT PRIMARY KEY,cut INTEGER);"
            "CREATE TABLE rounds(round INTEGER,stage TEXT,PRIMARY KEY(round,stage)) WITHOUT ROWID;"
            "CREATE TABLE active_fences(fid TEXT PRIMARY KEY,state BLOB);"
            "CREATE TABLE members(fid TEXT,aid TEXT,PRIMARY KEY(fid,aid)) WITHOUT ROWID;");return db;
    }
    std::map<S,Fence>::iterator findFence(const S &fid){
        auto it=fences.find(fid);if(it!=fences.end())return it;
        Query q(db,"SELECT state FROM active_fences WHERE fid=?");q.text(1,fid);
        if(!q.step())return fences.end();
        S state=q.blob(0);Query del(db,"DELETE FROM active_fences WHERE fid=?");del.text(1,fid);del.step();
        return fences.emplace(fid,Fence::decode(state)).first;
    }
    void spillFences(const S &keep){
        while(fences.size()>32){
            auto it=fences.begin();if(it->first==keep)++it;
            Query q(db,"INSERT OR REPLACE INTO active_fences VALUES(?,?)");q.text(1,it->first);q.blob(2,it->second.encode());q.step();fences.erase(it);
        }
    }
    Fields expand(Fields e,const S &t) {
        if(t=="ORDER-STREAM") {
            S sid=get(e,"sid"),id=stream(e),old;
            aliasRead.text(1,sid);if(aliasRead.step())old=aliasRead.text(0);aliasRead.reset();
            need(old.empty()||old==id,"rebound evidence sid "+sid);
            aliasWrite.text(1,sid);aliasWrite.text(2,id);aliasWrite.step();aliasWrite.reset();
            if(aliasesCache.size()>=4096)aliasesCache.clear();
            aliasesCache[sid]=id;
        } else if(e.count("sid") && (t=="ORDER-ACCESS"||t=="ORDER-OBLIGATION")) {
            S sid=e["sid"],id;
            auto i=aliasesCache.find(sid);if(i!=aliasesCache.end())id=i->second;
            else {aliasRead.text(1,sid);if(aliasRead.step())id=aliasRead.text(0);aliasRead.reset();}
            need(!id.empty(),"undefined evidence sid "+sid);
            auto vs=split(id,':');need(vs.size()==5,"invalid private alias");
            int j=0;for(auto k:{"session","node","cpu","contextGeneration"}){
                need(!e.count(k)||e[k]==vs[j],S("conflicting evidence stream ")+k);e[k]=vs[j++];
            }e.erase("sid");
        } return e;
    }
    S selection(const Fields &b) {
        S sql="stream=? AND present=1 AND seq<=?";
        S d=get(b,"domain"),a=get(b,"accessClass");
        need(d=="ish"||d=="osh"||d=="sy","unknown fence domain");
        need(a=="all"||a=="ld"||a=="st","unknown fence access filter");
        if(d=="ish"&&domain=="split-ISH")sql+=" AND target="+json(get(b,"node"));
        if(a=="ld")sql+=" AND kind IN ('load','atomic')";
        if(a=="st")sql+=" AND kind IN ('store','atomic')";
        return sql;
    }
    void bindSelection(Query &q,const Fields &b){q.text(1,stream(b));q.integer(2,number(b,"cutSeq"));}
    Aggregate aggregate(const Fields &b){
        S id=stream(b)+"/"+get(b,"domain")+"/"+get(b,"accessClass");
        int64_t cut=number(b,"cutSeq");
        auto it=prefixes.find(id);
        Aggregate a;
        if(it!=prefixes.end()&&it->second.cut<=cut)a=it->second;
        int64_t after=a.cut;
        if(a.memberPath.empty())a.memberPath=scratch+"/prefix-"+std::to_string(++prefixSerial);
        std::ofstream members(a.memberPath,std::ios::binary|std::ios::app);
        if(!members)throw Tooling("cannot open prefix spill");
        Query rows(db,"SELECT summary,aid FROM access WHERE "+selection(b)+" AND seq>? ORDER BY seq,aid");
        bindSelection(rows,b);rows.integer(3,after);
        while(rows.step()){
            Summary s=decodeSummary(rows.blob(0));++a.count;a.errors|=s.errors;a.delayed|=s.delayed;
            a.acquire|=s.acquire;a.homes.insert(s.home);a.kinds.insert(s.kind);
            // Only the >=2 cardinality is used; two exact distinct witnesses
            // are sufficient. Home and kind sets are topology/schema bounded.
            if(s.kind=="store"&&a.storeLines.size()<2)a.storeLines.insert(s.line);
            auto h=a.latest.find(s.home);if(h==a.latest.end())a.latest[s.home]=s.latest;else h->second=std::max(h->second,s.latest);
            S aid=rows.text(1);
            if(a.count>1){members.put(',');++a.memberBytes;}
            members.write(aid.data(),aid.size());a.memberBytes+=aid.size();
        }
        members.close();if(!members)throw Tooling("prefix spill disk full");
        a.cut=cut;
        if(prefixes.size()>256)prefixes.clear();
        prefixes[id]=a;
        return a;
    }
    bool setup(const Fence &f){return measuredScope && opt(f.begin,"measurement")=="setup";}
    void memberInsert(const S &fid,const S &aid){
        Query q(db,"INSERT OR IGNORE INTO members VALUES(?,?)");q.text(1,fid);q.text(2,aid);q.step();
    }
    void snapshot(Fence &f,const S &fid,const Fields &e){
        need(!f.begin.empty(),"snapshot without BEGIN "+fid);
        S phase=get(e,"phase");
        bool chunked=e.count("chunks");
        if(!chunked){need(phase=="SNAPSHOT","orphan snapshot continuation");need(f.snapshot.empty(),"missing/duplicate causal phase SNAPSHOT");}
        if(f.snapshot.empty()){
            f.snapshot=e;f.events.push_back(e);f.chunked=chunked;
            if(chunked){f.chunks=number(e,"chunks");f.total=number(e,"totalEntries");}
            store.flush();
            if(!setup(f)){
                S where=selection(f.begin);
                Aggregate a=aggregate(f.begin);f.expected=a.count;f.expectedBytes=a.memberBytes;
                f.memberPath=a.memberPath;
                f.memberFile.reset(new std::ifstream(a.memberPath,std::ios::binary));
                if(!*f.memberFile)throw Tooling("cannot read prefix spill");
            }
        }
        if(chunked){
            auto count=number(e,"chunks"),index=number(e,"chunkIndex"),total=number(e,"totalEntries");
            need(count>=1 && index>=0 && index<count && total>=0 && (phase=="SNAPSHOT")== (index==0),"invalid fence snapshot chunk index/count");
            need(index==f.index,"changed/missing/duplicate fence snapshot chunk");
            for(auto k:{"cutSeq","kind","domain","accessClass","chunks","totalEntries","clockAligned","clockSource"})
                need(opt(e,k)==opt(f.snapshot,k),"changed/missing/duplicate fence snapshot chunk");
            need(count==f.chunks && total==f.total,"changed snapshot totals");
        }
        const S &serialized=get(e,"accesses");
        int64_t valueCount=serialized=="none"?0:1+std::count(serialized.begin(),serialized.end(),',');
        if(chunked)need(valueCount<=256 && valueCount==number(e,"accessCount"),
            "invalid fence snapshot chunk membership count fid="+fid+" chunkIndex="+opt(e,"chunkIndex")+" accessCount="+opt(e,"accessCount")+" actualEntries="+std::to_string(valueCount));
        bool fast=false;
        if(!setup(f)&&!f.unordered&&chunked){
            S expected(serialized=="none"?0:serialized.size(),'\0');
            if(f.matchedBytes){char comma=0;f.memberFile->get(comma);need(comma==',',"snapshot is not the actual predecessor cut");++f.matchedBytes;}
            f.memberFile->read(&expected[0],expected.size());
            fast=f.memberFile->gcount()==int64_t(expected.size())&&(expected==serialized||(expected.empty()&&serialized=="none"));
            if(fast){f.matchedBytes+=expected.size();f.matched+=valueCount;f.members+=valueCount;membersDone+=valueCount;}
        }
        auto values=fast?std::vector<S>():split(serialized);
        // Old unchunked schema uses a set (duplicates collapse); chunked schema
        // explicitly forbids duplicate members. Preserve that distinction.
        if(!chunked){auto unique=csv(get(e,"accesses"));values.assign(unique.begin(),unique.end());}
        for(const auto &aid:values){
            ++f.members;++membersDone;
            if(setup(f)){memberInsert(fid,aid);continue;}
            if(!f.unordered){
                f.unordered=true;f.cursor.reset();
                Query prior(db,"SELECT aid FROM access WHERE "+selection(f.begin)+" ORDER BY seq,aid LIMIT ?");
                bindSelection(prior,f.begin);prior.integer(3,f.matched);while(prior.step())memberInsert(fid,prior.text(0));
            }
            Query valid(db,"SELECT 1 FROM access WHERE "+selection(f.begin)+" AND aid=?");
            bindSelection(valid,f.begin);valid.text(3,aid);need(valid.step(),"snapshot is not the actual predecessor cut");
            memberInsert(fid,aid);
        }
        ++f.index;
        if(!chunked || f.index==f.chunks){
            if(f.chunked)need(f.members==f.total,"missing/duplicate fence snapshot members");
            if(f.unordered||setup(f)){
                Query c(db,"SELECT count(*) FROM members WHERE fid=?");c.text(1,fid);c.step();
                need(!f.chunked || c.integer(0)==f.members,"missing/duplicate fence snapshot members");
                if(!setup(f))need(c.integer(0)==f.expected,"snapshot is not the actual predecessor cut");
            }else if(!setup(f))need(f.members==f.expected&&(!f.chunked||f.matchedBytes==f.expectedBytes),"snapshot is not the actual predecessor cut");
            f.cursor.reset();f.memberFile.reset();f.complete=true;
        }
    }
    void closure(const Summary &s){
        need(!(s.errors&BadEnd),"missing/duplicate child terminal");
        need(!(s.errors&BadReg),"missing/duplicate causal phase REGISTER");
        need(!(s.errors&BadProof),"transport send is not completion proof");
        need(!(s.errors&NoChildren),"cut missing causal child obligations");
        need(s.latest.first>=0,"cut predecessor has no terminal obligation");
        need(!(s.errors&BadIds),"missing/extra registered cut child");
    }
    void returned(Fence &f,const S &fid,const Fields &ret){
        need(!f.begin.empty(),"missing BEGIN at EOF "+fid);
        need(!f.snapshot.empty(),"missing SNAPSHOT at EOF "+fid);
        need(f.complete,"incomplete fence snapshot chunks "+fid);
        auto &b=f.begin;auto &sn=f.snapshot;
        need(pos(b)<=pos(sn)&&pos(sn)<pos(ret),"fence return before snapshot (dependency cycle if timestamp reverses)");
        need(number(sn,"clockAligned")==1,"fence causal timestamps lack explicit aligned clock proof");
        for(auto &e:f.events){
            need(get(e,"cutSeq")==get(b,"cutSeq"),"retry/response changed fence cut");
            need(get(e,"domain")==get(b,"domain"),"retry/response changed fence domain");
            need(get(e,"kind")==get(b,"kind")&&get(e,"accessClass")==get(b,"accessClass"),"retry/response changed fence kind/access class");
        }
        need(get(b,"kind")=="dmb"||get(b,"kind")=="dsb","unknown fence kind");
        S measurement=opt(b,"measurement",tc==264?"scope":"completion");
        bool measured=measurement!="setup"&&measurement!="precheck";
        tagged|=b.count("measurement")||sn.count("measurement")||ret.count("measurement");
        if(b.count("measurement")){
            need(opt(sn,"measurement")==measurement&&opt(ret,"measurement")==measurement,"fence measurement identity changed");
            need(opt(b,"initiator")==get(b,"node")+":"+get(b,"cpu")&&opt(sn,"initiator")==opt(b,"initiator"),"fence initiator changed");
        }
        if(measurement=="precheck")prechecks[get(b,"node")+":"+get(b,"cpu")].insert(get(b,"kind")+"-"+get(b,"domain"));
        if(setup(f))return;
        need(f.expected>0||!measured,"empty fabricated fence cut");
        store.flush();
        std::set<S> homes,kinds,lines;bool acquire=false;uint32_t delayed=0;bool installComplete=false;
        auto elided=csv(opt(sn,"elided","-")),targets=csv(get(sn,"targets"));
        Aggregate agg=aggregate(b);
        need(agg.count==f.expected,"snapshot is not the actual predecessor cut (late architectural predecessor)");
        if(tc==264){
            Summary s;s.errors=agg.errors;s.latest={0,0};closure(s);
            for(auto &h:agg.latest){
                need(h.second<=pos(ret),"fence returned before child ACK/data completion");
                if(elided.count(h.first))need(h.second<=pos(sn),"elided Home has no completed predecessor proof at snapshot");
            }
            need(!(agg.errors&BadOrder),"fence returned before child ACK/data completion");homes=agg.homes;
        }else{
          Query rows(db,"SELECT aid,summary,state FROM access WHERE "+selection(b)+" ORDER BY seq,aid");bindSelection(rows,b);
          while(rows.step()){
            Summary s=decodeSummary(rows.blob(1));closure(s);
            need(!(s.errors&BadOrder)&&s.latest<=pos(ret),"fence returned before child ACK/data completion");
            if(elided.count(s.home))need(s.latest<=pos(sn),"elided Home has no completed predecessor proof at snapshot");
            homes.insert(s.home);kinds.insert(s.kind);if(s.kind=="store")lines.insert(s.line);acquire|=s.acquire;delayed|=s.delayed;
            if(tc==260 && measured){
                Access a=Access::decode(rows.blob(2));
                for(auto &c:a.children)for(auto &end:c.second.events)if(get(end,"phase")=="COMPLETE"){
                    S k=get(end,"kind");if(k=="install")installComplete=true;
                    for(auto &inj:a.injections)if(opt(inj,"phase")=="TRIGGER"&&opt(inj,"round")==get(b,"round")&&num(opt(inj,"delayTicks",opt(inj,"delay","0")))>0)
                        delayed|=k=="publication"?1:k=="invalidate"?2:k=="clear"?4:k=="install"?8:0;
                }
            }
          }
        }
        // Mark only the newly extended selected interval. Existing selected
        // rows are immutable and remain protected against late endpoints.
        Query prior(db,"SELECT coalesce(max(cut),-1) FROM cuts WHERE identity=?");
        S cutId=stream(b)+"/"+get(b,"domain")+"/"+get(b,"accessClass");prior.text(1,cutId);prior.step();int64_t marked=prior.integer(0);
        Query mark(db,"UPDATE access SET selected=1 WHERE "+selection(b)+" AND seq>?");bindSelection(mark,b);mark.integer(3,marked);mark.step();
        Query saveCut(db,"INSERT OR REPLACE INTO cuts VALUES(?,?)");saveCut.text(1,cutId);saveCut.integer(2,std::max(marked,number(b,"cutSeq")));saveCut.step();
        std::set<S> combined=targets;combined.insert(elided.begin(),elided.end());
        std::vector<S> overlap;std::set_intersection(targets.begin(),targets.end(),elided.begin(),elided.end(),std::back_inserter(overlap));
        need(combined==homes&&overlap.empty(),"fence targets omit/expand actual Homes");
        need(number(ret,"pending")==0&&number(ret,"retireCount")==1,"fence retired twice/with holes");
        if(measured){
            need(number(ret,"unrelatedProgress")>0,"unrelated PE did not progress during fence");
            int64_t r=number(b,"round");S stage=get(b,"stage");
            auto stages=tc==264?std::set<S>{"ish","osh","sy"}:std::set<S>{"publication","invalidate","clear","install"};
            need(r>=0&&r<rounds&&stages.count(stage),"missing/duplicate actual per-stage fence");
            Query exists(db,"SELECT 1 FROM rounds WHERE round=? AND stage=?");exists.integer(1,r);exists.text(2,stage);
            need(!exists.step(),"missing/duplicate actual per-stage fence");
            Query done(db,"INSERT INTO rounds VALUES(?,?)");done.integer(1,r);done.text(2,stage);done.step();++seenCount;
        }
        if(tc==260&&measured){
            need(get(b,"kind")+"-"+get(b,"domain")==variant,"actual fence instruction/domain differs from variant");
            int requiredHomes=get(b,"domain")=="ish"&&domain=="split-ISH"?std::min(2,sockets):2;
            need(kinds.count("store")&&kinds.count("load")&&kinds.count("atomic")&&int(homes.size())>=requiredHomes,"fence cut lacks two Homes, load/acquire, store or atomic");
            need(lines.size()>=2,"fence cut lacks two distinct store lines");need(acquire,"fence cut missing acquire predecessor");
            S stage=get(b,"stage");uint32_t bit=stage=="publication"?1:stage=="invalidate"?2:stage=="clear"?4:stage=="install"?8:0;
            if(stage=="install"&&!installComplete)bit=4;
            need(bit&&(delayed&bit),"target completion delay injection did not actually trigger");
        }
        if(tc==264&&measured){
            need(!f.scope.empty(),"missing actual scope snapshot");auto &e=f.scope;
            std::set<S> expectedNodes;for(int i=0;i<nodes;++i)expectedNodes.insert(std::to_string(i));
            if(get(b,"domain")=="ish"&&domain=="split-ISH")expectedNodes={get(b,"node")};
            need(csv(get(e,"coveredNodes"))==expectedNodes&&csv(get(e,"targets"))==targets,"ISH/OSH/SY domain snapshot mismatch");
            need(number(e,"unrelatedProgress")>0&&number(e,"unrelatedPending")>0&&number(e,"collectiveParticipants")==1&&number(e,"postCutWaited")==0,"fence waited on unrelated PE/post-cut or used rendezvous");
        }
    }
    void consume(const S &t,Fields e,const S &raw){
        ++eventsDone;
        progress();
        if(e.count("tc"))need(number(e,"tc")==tc,"mixed testcase identities in trace");
        need(!e.count("_checker_chunk"),"reserved checker field in evidence");
        e=expand(std::move(e),t);
        if(t=="ORDER-EVIDENCE"){
            need(opt(e,"version")=="2"&&opt(e,"scope")=="measured","unknown evidence schema/scope");measuredScope=true;
        }
        if(t=="ORDER-ACCESS"||t=="ORDER-OBLIGATION"|| (t=="ORDER-INJECT"&&opt(e,"phase")=="TRIGGER"&&e.count("session")&&e.count("contextGeneration")&&e.count("orderSeq")&&e.count("cpu")&&e.count("node"))){
            S prefix=stream(e)+"/";int64_t seq=number(e,"orderSeq");
            for(auto i=prefixes.lower_bound(prefix);i!=prefixes.end()&&i->first.compare(0,prefix.size(),prefix)==0;){
                if(seq<=i->second.cut)i=prefixes.erase(i);else ++i;
            }
            store.mutate(e,[&](Access &a){
                if(t=="ORDER-ACCESS"){need(a.arch.empty(),"duplicate architectural access "+stream(e)+get(e,"orderSeq"));a.arch=e;}
                else if(t=="ORDER-INJECT")a.injections.push_back(e);
                else {
                    S id=get(e,"childId")+'\0'+get(e,"kind");auto &h=a.children[id].events;
                    if(a.selected&&(get(e,"phase")=="REGISTER"||get(e,"phase")=="COMPLETE"||get(e,"phase")=="CANCEL"))throw Invalid("late/duplicate child endpoint for verified cut");
                    h.push_back(e);
                    // Final unselected REGISTER->terminal relations are
                    // checked by the bounded EOF cursor; selected closure is
                    // checked immediately at RETURN.
                }
            });
        }else if(t=="ORDER-FENCE"&&e.count("phase")&&e.count("fenceId")){
            S fid=stream(e)+get(e,"fenceId"),phase=get(e,"phase");
            auto it=findFence(fid);
            if(it==fences.end()){
                Query old(db,"SELECT state FROM fence_ids WHERE fid=?");old.text(1,fid);
                if(old.step()){
                    Fields saved=decode(old.blob(0));
                    need(phase!="BEGIN"&&phase!="SNAPSHOT"&&phase!="SNAPSHOT-ACCESS"&&phase!="RETURN","duplicate/late fence phase "+fid);
                    for(auto k:{"cutSeq","domain","kind","accessClass"})need(get(e,k)==get(saved,k),"retry/response changed fence descriptor");
                    if(phase=="RETRY"||phase=="RESPONSE_REPLAY")need(opt(e,"retireCount","1")=="1","duplicate fence/response caused extra retirement");
                    if(phase=="REGISTER_RETIRE"&&get(saved,"kind")=="dsb"){
                        need(opt(saved,"_register_retired")!="1","DSB missing/duplicate REGISTER_RETIRE");
                        need(pos(saved)<pos(e),"DSB non-memory instruction retired early");
                    }
                    return;
                }
                it=fences.emplace(fid,Fence()).first;
            }
            Fence &f=it->second;
            if(!f.begin.empty()&&phase!="SNAPSHOT-ACCESS")for(auto k:{"cutSeq","domain","kind","accessClass"})
                need(get(e,k)==get(f.begin,k),"retry/response changed fence descriptor");
            if(phase=="SNAPSHOT"||phase=="SNAPSHOT-ACCESS")snapshot(f,fid,e);
            else {
                if(phase=="BEGIN"||phase=="RETURN"||phase=="REGISTER_RETIRE")f.events.push_back(e);
                if(phase=="RETRY"||phase=="RESPONSE_REPLAY")need(opt(e,"retireCount","1")=="1","duplicate fence/response caused extra retirement");
                if(phase=="BEGIN"){need(f.begin.empty(),"missing/duplicate causal phase BEGIN");f.begin=e;}
                if(phase=="RETURN"){
                    need(std::count_if(f.events.begin(),f.events.end(),[](const Fields &x){return get(x,"phase")=="RETURN";})==1,"missing/duplicate causal phase RETURN");
                    returned(f,fid,e);
                }
                if(phase=="REGISTER_RETIRE"){
                    auto r=std::find_if(f.events.begin(),f.events.end(),[](const Fields &x){return get(x,"phase")=="RETURN";});
                    need(get(f.begin,"kind")!="dsb"||(r!=f.events.end()&&pos(*r)<pos(e)),"DSB non-memory instruction retired early");
                }
                if((phase=="RETURN"&&get(f.begin,"kind")=="dmb")||(phase=="REGISTER_RETIRE"&&get(f.begin,"kind")=="dsb"))retire(it);
            }
            spillFences(fid);
        }else if(t=="ORDER-SCOPE"&&opt(e,"phase")=="SNAPSHOT"){
            S fid=stream(e)+get(e,"fenceId");auto it=findFence(fid);if(it==fences.end())it=fences.emplace(fid,Fence()).first;
            auto &f=it->second;need(f.scope.empty(),"missing actual scope snapshot (duplicate)");f.scope=e;spillFences(fid);
        }
        if(t!="ORDER-ACCESS"&&t!="ORDER-OBLIGATION"&&t!="ORDER-FENCE"&&t!="ORDER-SCOPE"&&t!="ORDER-STREAM"){
            metadata<<raw<<'\n';if(!metadata)throw Tooling("metadata disk full");
        }
    }
    void continuation(const S &raw){
        ++eventsDone;
        progress();
        // Continuations have the same bounded descriptor on both sides of the
        // large member field. Parse the descriptor only, borrow member bytes.
        size_t a=raw.find("accesses=");need(a!=S::npos,"missing field accesses");a+=9;
        size_t b=raw.find_first_of(" \t\r\n",a);if(b==S::npos)b=raw.size();
        Fields e=fields(raw);
        S fid=stream(e)+get(e,"fenceId");auto it=findFence(fid);
        need(it!=fences.end(),"orphan snapshot continuation");Fence &f=it->second;
        e["accesses"]=raw.substr(a,b-a);snapshot(f,fid,e);
    }
    void continuation(const S &raw,const S &fid){
        ++eventsDone;
        progress();
        auto it=findFence(fid);need(it!=fences.end(),"orphan snapshot continuation");
        Fence &f=it->second;
        for(auto k:{"session","node","cpu","contextGeneration","fenceId","cutSeq","kind","domain","accessClass","chunks","totalEntries","clockAligned","clockSource"})
            need(token(raw,k)==get(f.snapshot,k),"changed/missing/duplicate fence snapshot chunk");
        if(raw.find("tc=")!=S::npos)need(num(S(token(raw,"tc")))==tc,"mixed testcase identities in trace");
        need(raw.find("_checker_chunk=")==S::npos,"reserved checker field in evidence");
        int64_t index=num(S(token(raw,"chunkIndex")));
        need(index==f.index&&index<f.chunks&&index>0,"changed/missing/duplicate fence snapshot chunk");
        auto data=token(raw,"accesses");int64_t n=data=="none"?0:1+std::count(data.begin(),data.end(),',');
        need(n<=256&&n==num(S(token(raw,"accessCount"))),"invalid fence snapshot chunk membership count fid="+fid+" chunkIndex="+std::to_string(index));
        if(setup(f)||f.unordered){continuation(raw);--eventsDone;return;}
        S expected(data=="none"?0:data.size(),'\0');
        if(f.matchedBytes){char comma=0;f.memberFile->get(comma);need(comma==',',"snapshot is not the actual predecessor cut");++f.matchedBytes;}
        f.memberFile->read(&expected[0],expected.size());
        if(f.memberFile->gcount()!=int64_t(expected.size())||!(expected==data||(expected.empty()&&data=="none"))){
            // Restore stream location before the general exact-set fallback.
            f.memberFile->clear();f.memberFile->seekg(f.matchedBytes?f.matchedBytes-1:0);
            continuation(raw);--eventsDone;return;
        }
        f.matchedBytes+=data.size();f.matched+=n;f.members+=n;membersDone+=n;++f.index;
        if(f.index==f.chunks){
            need(f.members==f.total,"missing/duplicate fence snapshot members");
            need(f.members==f.expected&&f.matchedBytes==f.expectedBytes,"snapshot is not the actual predecessor cut");
            f.memberFile.reset();f.complete=true;
        }
    }
    void retire(std::map<S,Fence>::iterator it){
        auto &f=it->second;
        // Replays have already had their exact descriptor and retireCount
        // checked. A compact disk tombstone detects duplicate closed fences.
        Fields saved=f.begin;
        for(auto &e:f.events)if(get(e,"phase")=="RETURN"){saved["tick"]=get(e,"tick");saved["eventSeq"]=get(e,"eventSeq");}
        saved["_register_retired"]=std::any_of(f.events.begin(),f.events.end(),[](const Fields &e){return get(e,"phase")=="REGISTER_RETIRE";})?"1":"0";
        Query q(db,"INSERT INTO fence_ids VALUES(?,?)");q.text(1,it->first);q.blob(2,encode(saved));q.step();
        Query del(db,"DELETE FROM members WHERE fid=?");del.text(1,it->first);del.step();
        // A closed fence needs no access/child objects in RAM. Subsequent
        // cumulative cuts use exact disk identity/prefix files and fixed-size
        // aggregates. In particular no generation-sized cache survives RETURN.
        store.flush();
        ++fencesDone;fences.erase(it);
    }
    void finish(){
        store.flush();
        // Unselected children still contribute REGISTER->terminal edges to the
        // reference DAG. It uses the LAST endpoint of each phase (duplicates
        // are separately rejected only when cut-selected). Check that final
        // relation at EOF, not a transient edge later overwritten in the input.
        Query children(db,"SELECT aid FROM access WHERE backwards=1 LIMIT 1");
        need(!children.step(),"dependency cycle REGISTER -> terminal -> timestamp");
        auto validate=[&](const S &fid,Fence &f){
            need(!f.begin.empty(),"missing BEGIN at EOF "+fid);need(!f.snapshot.empty(),"missing SNAPSHOT at EOF "+fid);
            need(f.complete,"incomplete fence snapshot chunks "+fid);
            auto r=std::find_if(f.events.begin(),f.events.end(),[](const Fields &e){return get(e,"phase")=="RETURN";});
            need(r!=f.events.end(),"missing RETURN at EOF "+fid);
            need(setup(f)||get(f.begin,"kind")!="dsb","DSB non-memory instruction retired early");
        };
        for(auto &x:fences)validate(x.first,x.second);
        Query spilled(db,"SELECT fid,state FROM active_fences");uint64_t spilledCount=0;
        while(spilled.step()){Fence f=Fence::decode(spilled.blob(1));validate(spilled.text(0),f);++spilledCount;}
        need(fencesDone+fences.size()+spilledCount>0,"missing actual fence cut histories");
        if(tc==264&&tagged){
            std::set<S> expected;auto cpus=sockets==2&&threads==2?std::vector<int>{0,2}:std::vector<int>();
            if(cpus.empty())for(int c=0;c<threads;++c)cpus.push_back(c);
            std::multiset<S> values={"dmb-ish","dmb-osh","dmb-sy","dsb-ish","dsb-osh","dsb-sy"};
            for(int n=0;n<nodes;++n)for(int c:cpus)expected.insert(std::to_string(n)+":"+std::to_string(c));
            std::set<S> actual;for(auto &v:prechecks){actual.insert(v.first);need(v.second==values,"missing/duplicate actual six-instruction precheck histories");}
            need(actual==expected,"missing/duplicate actual six-instruction precheck histories");
        }
        auto stages=tc==264?std::set<S>{"ish","osh","sy"}:std::set<S>{"publication","invalidate","clear","install"};
        need(seenCount==size_t(rounds)*stages.size(),"missing/duplicate actual per-stage fence");
        metadata.flush();if(!metadata)throw Tooling("metadata disk full");db.exec("COMMIT");
    }
};

static bool selectedTag(const S &t) {
    static const std::set<S> tags={"ORDER-LAUNCH","ORDER-MANIFEST","ORDER-META","ORDER-ROLE","ORDER-RESULT","ORDER_ROUND_DONE",
        "UBCC-STATE","HOME-STATE","CPU-STATE","EP-STATE","NODE-STATE","PHASE","ORDER-INJECT","RESOURCE-RESULT","ORDER-STREAM","ORDER-EVIDENCE",
        "ORDER-FENCE","ORDER-ACCESS","ORDER-OBLIGATION","ORDER-SCOPE","ORDER-CPU-PRECHECK","PROCESS-MANIFEST-INSTANTIATED","PROCESS-MANIFEST-FINAL","E2E-CPU-SWITCH","ORDER-CONTROL"};
    return tags.count(t);
}
struct Event { S tag,raw;Fields e;Pos at;size_t source; };
struct Later {bool operator()(const Event &a,const Event &b)const{return std::tie(a.at,a.source)>std::tie(b.at,b.source);} };
int main(int argc,char **argv){
    S resultPath,metadataPath,scratch,domain,variant;
    int tc=0,nodes=0,sockets=0,threads=0,rounds=0,maxMiB=768;
    std::vector<std::tuple<S,S,uint64_t>> inputs;
    for(int i=1;i<argc;++i){S k=argv[i];auto value=[&](){if(++i>=argc)throw Tooling("missing argument "+k);return S(argv[i]);};
        if(k=="--result")resultPath=value();else if(k=="--metadata")metadataPath=value();else if(k=="--scratch")scratch=value();
        else if(k=="--tc")tc=num(value());else if(k=="--nodes")nodes=num(value());else if(k=="--sockets")sockets=num(value());
        else if(k=="--threads")threads=num(value());else if(k=="--rounds")rounds=num(value());else if(k=="--domain")domain=value();
        else if(k=="--variant")variant=value();else if(k=="--max-rss-mib")maxMiB=num(value());
        else if(k=="--file"){S p=value(),sha=value();uint64_t n=num(value());inputs.emplace_back(p,sha=="-"?"":sha,n);}
        else throw Tooling("unknown argument "+k);
    }
    S verdict="PASS",message;uint64_t bytes=0,records=0;bool archives=true;
    std::unique_ptr<Checker> checker;std::vector<std::unique_ptr<Source>> sources;
    Progress receipt(scratch);
    auto start=std::chrono::steady_clock::now();
    try{
        if(maxMiB<64)throw Tooling("max-rss-mib below minimum 64 MiB");
        // AS is an emergency catch, NOT the spill policy. The cache has a much
        // smaller proactive budget, decoders use bounded 128 KiB blocks.
        rlimit lim{rlim_t(maxMiB)*1024*1024,RLIM_INFINITY};rlimit old;getrlimit(RLIMIT_AS,&old);
        lim.rlim_max=old.rlim_max;lim.rlim_cur=std::min(lim.rlim_cur,old.rlim_cur);setrlimit(RLIMIT_AS,&lim);
        receipt.publish(true);
        checker.reset(new Checker(scratch,metadataPath,size_t(maxMiB)*1024*1024/8,tc,nodes,sockets,threads,rounds,domain,variant,receipt));
        for(auto &p:inputs)sources.emplace_back(new Source(std::get<0>(p),std::get<1>(p),std::get<2>(p),receipt));
        std::priority_queue<Event,std::vector<Event>,Later> queue;
        std::vector<Pos> last(sources.size(),{-1,-1});
        std::vector<S> chunkFence(sources.size());
        auto advance=[&](size_t i){auto &s=*sources[i];while(s.nextLine()){
            S t=tag(s.line);if(!selectedTag(t))continue;
            if(t=="ORDER-FENCE"&&s.line.find("phase=SNAPSHOT-ACCESS ")!=S::npos){
                Pos at{num(S(token(s.line,"tick"))),num(S(token(s.line,"eventSeq")))};
                if(at<last[i])throw Tooling("non-monotone producer file needs external merge: "+s.path);
                last[i]=at;queue.push(Event{t,s.line,{{"_continuation","1"}},at,i});return;
            }
            Fields e=t=="ORDER-FENCE"?fenceFields(s.line):fields(s.line);
            bool timed=(t=="ORDER-ACCESS"||t=="ORDER-OBLIGATION"||t=="ORDER-FENCE"||t=="ORDER-SCOPE"||t=="ORDER-INJECT")&&e.count("tick")&&e.count("eventSeq");
            if(!timed){checker->consume(t,std::move(e),s.line);continue;}
            Pos at=pos(e);
            // Physical producer streams are sorted by their aligned clock.
            // Refuse an unsupported merge as tooling, never a fabricated FAIL.
            if(at<last[i])throw Tooling("non-monotone producer file needs external merge: "+s.path+" record="+std::to_string(s.records));
            last[i]=at;queue.push(Event{t,s.line,std::move(e),at,i});return;
        }};
        for(size_t i=0;i<sources.size();++i)advance(i);
        receipt.stage("streaming-process");
        while(!queue.empty()){
            // Moving the payload leaves the heap ordering key (at, source)
            // intact; copying a 3-KiB chunk/map here dominated the hot path.
            Event e=std::move(const_cast<Event &>(queue.top()));queue.pop();
            if(e.e.count("_continuation"))checker->continuation(e.raw,chunkFence[e.source]);
            else {
                if(e.tag=="ORDER-FENCE"&&opt(e.e,"phase")=="SNAPSHOT")chunkFence[e.source]=stream(e.e)+get(e.e,"fenceId");
                checker->consume(e.tag,std::move(e.e),e.raw);
            }
            advance(e.source);
        }
        checker->finish();
    }catch(const Invalid &e){verdict="FAIL";message=e.what();}
     catch(const std::exception &e){verdict="ERROR(tooling)";message=e.what();}
    // Even on a determinate rejection, authenticate ALL archive bytes. Do not
    // call a short/truncated archive PASS, and do not charge a prefix as a full
    // 69.5-GiB benchmark. No decoded payload is ever written to disk.
    for(size_t i=0;i<inputs.size();++i){
        try{
            if(receipt.phase!="streaming-authenticate")receipt.stage("streaming-authenticate");
            if(i>=sources.size())sources.emplace_back(new Source(std::get<0>(inputs[i]),std::get<1>(inputs[i]),std::get<2>(inputs[i]),receipt));
            sources[i]->drain();bytes+=sources[i]->total;records+=sources[i]->records;
        }catch(const std::exception &e){archives=false;verdict="ERROR(tooling)";message+="; "+S(e.what());}
    }
    try{receipt.stage("streaming-complete");}catch(const std::exception &e){verdict="ERROR(tooling)";message=e.what();}
    rusage usage{};getrusage(RUSAGE_SELF,&usage);
    double elapsed=std::chrono::duration<double>(std::chrono::steady_clock::now()-start).count();
    std::ofstream out(resultPath);
    out<<"{\"verdict\":"<<json(verdict)<<",\"message\":"<<json(message)<<",\"elapsed_s\":"<<elapsed
       <<",\"vm_hwm_kib\":"<<usage.ru_maxrss<<",\"decoded_bytes\":"<<bytes<<",\"parsed_physical_lines\":"<<records
       <<",\"archives_verified\":"<<(archives?"true":"false")<<",\"events\":"<<(checker?checker->eventsDone:0)
       <<",\"fences\":"<<(checker?checker->fencesDone:0)<<",\"members\":"<<(checker?checker->membersDone:0)
       <<",\"spill_writes\":"<<(checker?checker->store.spills:0)<<"}\n";
    if(!out)return 2;
    std::cout<<verdict<<": "<<message<<" bytes="<<bytes<<" seconds="<<elapsed<<std::endl;
    return verdict=="PASS"?0:verdict=="FAIL"?1:2;
}
