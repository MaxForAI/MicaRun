// Stdio adapter for the pinned upstream llama.cpp C API. Nothing listens on a port.
#include "llama.h"
#include "gguf.h"
#include <nlohmann/json.hpp>
#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <poll.h>
#include <stdexcept>
#include <vector>
#include <string>
#include <thread>
#include <unistd.h>

using json = nlohmann::json;
using namespace std;
using Clock = chrono::steady_clock;

static int ms(Clock::time_point from) {
    return int(chrono::duration_cast<chrono::milliseconds>(Clock::now()-from).count());
}
static void send(const json &value) {
    cout << value.dump(-1, ' ', false, json::error_handler_t::replace) << endl;
}
static void require(bool ok) {
    if (!ok) throw runtime_error("unsupported model or token stream");
}
static string metadata(const llama_model *model, const string &key) {
    char value[512];
    int n = llama_model_meta_val_str(model, key.c_str(), value, sizeof(value));
    return n > 0 && n < int(sizeof(value)) ? string(value,n) : "";
}
static vector<llama_token> render(const llama_model *model, const json &messages) {
    vector<llama_chat_message> rows;
    for (const auto &item : messages) {
        const auto &role = item.at("role").get_ref<const string &>();
        const auto &content = item.at("content").get_ref<const string &>();
        require(content.find('\0') == string::npos);
        rows.push_back({role.c_str(),content.c_str()});
    }
    const char *tmpl = llama_model_chat_template(model, nullptr);
    require(tmpl && !rows.empty());
    string prompt(4096, '\0');
    for (int i=0; i<2; ++i) {
        int n = llama_chat_apply_template(tmpl, rows.data(), rows.size(), true, prompt.data(), int(prompt.size()));
        require(n > 0 && n < 2 * 1024 * 1024);
        if (n < int(prompt.size())) { prompt.resize(n); break; }
        require(i==0);
        prompt.resize(n+1);
    }
    // Match the non-thinking form of chat templates which expose this switch.
    string spec(tmpl);
    if (spec.find("enable_thinking") != string::npos && spec.find("<think>") != string::npos
        && spec.find("</think>") != string::npos) {
        if (prompt.size() >= 8 && prompt.compare(prompt.size()-8,8,"<think>\n")==0) {
            prompt += "\n</think>\n\n";
        } else if (prompt.size()<10 || prompt.compare(prompt.size()-10,10,"</think>\n\n")!=0) {
            prompt += "<think>\n\n</think>\n\n";
        }
    }
    const auto *vocab = llama_model_get_vocab(model);
    int n = -llama_tokenize(vocab,prompt.data(),int(prompt.size()),nullptr,0,true,true);
    require(n>0 && n<=2*1024*1024);
    vector<llama_token> input(n);
    require(llama_tokenize(vocab,prompt.data(),int(prompt.size()),input.data(),n,true,true)==n);
    return input;
}

// Keep split UTF-8 characters buffered across token and resume boundaries.
static string piece(const llama_vocab *vocab, llama_token id, string &partial) {
    string bytes(512,'\0');
    int n=llama_token_to_piece(vocab,id,bytes.data(),int(bytes.size()),0,false);
    if (n<0 && n>=-65536) {
        bytes.resize(-n);
        n=llama_token_to_piece(vocab,id,bytes.data(),int(bytes.size()),0,false);
    }
    require(n>=0);
    partial.append(bytes,0,n);
    size_t i=0;
    while (i<partial.size()) {
        unsigned char c=partial[i];
        size_t need = c<0xc0 ? 1 : c<0xe0 ? 2 : c<0xf0 ? 3 : 4;
        if (i+need>partial.size()) break;
        i+=need;
    }
    string result=partial.substr(0,i);
    partial.erase(0,i);
    return result;
}

static json describe(const llama_model *model) {
    string arch=metadata(model,"general.architecture");
    auto key=[&](string suffix){return metadata(model,arch+"."+suffix);};
    const int n=llama_model_n_head(model);
    const string dim=key("attention.key_length");
    const string kind=metadata(model,"general.type");
    require((kind.empty() || kind=="model") && arch!="clip" && n>0 && llama_model_has_decoder(model)
            && !llama_model_has_encoder(model) && !llama_model_is_recurrent(model));
    require(metadata(model,"adapter.type").empty() && key("pooling_type").empty());
    require(!render(model,json::array({{{"role","user"},{"content","OK"}}})).empty());
    const auto splitCount=metadata(model,"split.count");
    const auto splitIndex=metadata(model,"split.no");
    require(splitIndex.empty() || stoi(splitIndex)==0);
    return {{"architecture",arch},{"shards",splitCount.empty()?1:stoi(splitCount)},
            {"layers",llama_model_n_layer(model)},
            {"heads",llama_model_n_head_kv(model)}, {"width",dim.empty()?llama_model_n_embd(model)/n:stoi(dim)},
            {"valueWidth",key("attention.value_length")},{"trained",llama_model_n_ctx_train(model)},
            {"name",metadata(model,"general.name")},{"description",metadata(model,"general.size_label")},
            {"quant",llama_ftype_name(llama_model_ftype(model))},
            {"hybrid",llama_model_is_hybrid(model) || llama_model_n_layer_swa(model)>0 ||
                       !key("attention.kv_lora_rank").empty() || !key("attention.key_length_mla").empty()},
            {"fileType",metadata(model,"general.file_type")},{"size",llama_model_size(model)}};
}

// There is one active request per worker. Only its owner can send a handoff
// between request and completion. Completed tokens have already gone to the host.
struct Handoff { int cursor; };
static void checkpoint(const json &request, int cursor) {
    pollfd input{STDIN_FILENO, POLLIN, 0};
    if (poll(&input, 1, 0)<=0 || !(input.revents & POLLIN)) return;
    string line;
    require(bool(getline(cin,line)));
    auto control=json::parse(line);
    require(control.value("handoff",false) && control.at("id")==request.at("id"));
    throw Handoff{cursor};
}

struct Decoder {
    llama_model *model;
    llama_context *ctx=nullptr;
    int allocated=0;
    int bits=0;
    explicit Decoder(llama_model *m):model(m){}
    void dropContext(){
        if(ctx){ llama_free(ctx); ctx=nullptr; }
        allocated=0;
    }
    ~Decoder(){ dropContext(); }

    void reset(int length,int precision) {
        if(ctx && bits==precision && allocated==length){
            llama_memory_clear(llama_get_memory(ctx),true);
            return;
        }
        dropContext();
        llama_context_params p=llama_context_default_params();
        p.n_ctx=length;
        p.n_batch=512;
        p.n_ubatch=256;
        p.n_threads=4;
        p.n_threads_batch=4;
        if(precision==8){
            p.type_k=p.type_v=GGML_TYPE_Q8_0;
            p.flash_attn_type=LLAMA_FLASH_ATTN_TYPE_ENABLED;
        }
        ctx=llama_init_from_model(model,p);
        require(ctx);
        allocated=length;
        bits=precision;
    }

    void reply(const json &req) {
        const auto start=Clock::now();
        const int window=req.at("context"), limit=req.at("maxTokens"), kv=req.at("kvBits");
        const auto *vocab=llama_model_get_vocab(model);
        auto ids=render(model,req.at("messages"));
        const int prompt=int(ids.size());
        if (prompt+limit>window) {
            send({{"event","rejected"},{"reason","context_length"},{"context",window},
                  {"promptTokens",prompt},{"maxOutputTokens",max(0,window-prompt)},
                  {"message","对话超过当前上下文，请缩短输入或降低输出上限。"}});
            return;
        }
        require(window<=llama_model_n_ctx_train(model) && window<=32768 && limit<=2048 && (kv==8||kv==16));
        const auto restored=req.at("prefix").get<vector<llama_token>>();
        string partial;
        bool visible=false;
        for(auto token:restored) {
            require(token>=0 && token<llama_vocab_n_tokens(vocab));
            if(!piece(vocab,token,partial).empty())visible=true;
            ids.push_back(token);
        }
        const int tokenizeMs=ms(start);
        send({{"event","prefill"},{"promptTokens",prompt}});
        auto prefill=Clock::now();
        // Allocate only this turn's working set. Do not reserve 32K for a greeting.
        reset(min(window,((prompt+limit+255)/256)*256),kv);
        unique_ptr<llama_batch_ext,decltype(&llama_batch_ext_free)> batch(
            llama_batch_ext_init(ctx),llama_batch_ext_free);
        require(bool(batch));
        auto evaluate=[&](int start,int count){
            llama_batch_ext_clear(batch.get());
            for(int i=0;i<count;++i){
                int idx=llama_batch_ext_add_token(batch.get(),0,ids[start+i]);
                const llama_pos pos=start+i;
                llama_batch_ext_set_pos(batch.get(),idx,&pos);
            }
            llama_batch_ext_set_output_logits(batch.get(),count-1,true);
            require(!llama_process(ctx,LLAMA_PROCESS_TYPE_DECODE,batch.get()));
        };
        // A precision switch must reconstruct the new KV layout. Treat the
        // already committed part as a fixed prefix. Ordinary restarts retain
        // the original single-token decode boundaries.
        const int changed=req.value("kvBoundary",0);
        require(changed>=0 && changed<=int(restored.size()) && (changed==0 || kv==8));
        const int fixed=prompt+changed;
        for(int i=0;i<fixed;i+=512){
            checkpoint(req,int(restored.size()));
            evaluate(i,min(512,fixed-i));
        }
        unique_ptr<llama_sampler,decltype(&llama_sampler_free)> sampler(
            llama_sampler_chain_init(llama_sampler_chain_default_params()),llama_sampler_free);
        float temp=req.at("temperature");
        if (temp>0) {
            llama_sampler_chain_add(sampler.get(),llama_sampler_init_top_p(.9f,1));
            llama_sampler_chain_add(sampler.get(),llama_sampler_init_temp(temp));
            llama_sampler_chain_add(sampler.get(),llama_sampler_init_dist(LLAMA_DEFAULT_SEED));
        } else llama_sampler_chain_add(sampler.get(),llama_sampler_init_greedy());
        for(int i=fixed;i<int(ids.size());++i){
            checkpoint(req,int(restored.size()));
            evaluate(i,1);
        }
        llama_synchronize(ctx);
        const int prefillMs=ms(prefill);
        auto decode=Clock::now();
        bool stopped=false;
        int first=-1;
        for(int i=int(restored.size());i<limit;++i) {
            checkpoint(req,i);
            auto token=llama_sampler_sample(sampler.get(),ctx,-1);
            if(llama_vocab_is_eog(vocab,token)){ stopped=true;break; }
            string text=piece(vocab,token,partial);
            if(!text.empty()) { visible=true; if(first<0)first=ms(start); }
            send({{"event","piece"},{"token",token},{"text",text}});
            ids.push_back(token);
            if(i+1<limit) evaluate(int(ids.size())-1,1);
        }
        if(!visible){
            send({{"event","rejected"},{"reason","no_visible_output"},{"message","模型没有生成可见内容。"}});
            return;
        }
        int count=int(ids.size())-prompt+int(stopped), elapsed=ms(decode);
        send({{"event","done"},{"tokens",count},{"promptTokens",prompt},{"tail",""},
              {"firstMs",first<0?json(nullptr):json(first)},{"context",window},{"kvBits",kv},
              {"tokenizeMs",tokenizeMs},{"prefillMs",prefillMs},{"decodeMs",elapsed},
              {"tps",1000.0*max(0,count-int(restored.size())-1)/max(1,elapsed)},
              {"finish",stopped?"stop":"length"},{"seconds",ms(start)/1000.0},
              {"activeBytes",llama_model_size(model)},{"precisionLevel",0},{"changes",0}});
    }
};

int main(int argc, char **argv) {
    try {
        require(argc==4);
        const string mode=argv[1];
        const int parent=stoi(argv[3]);
        thread([parent] {while(getppid()==parent) usleep(300000); _exit(0);}).detach();
        string line;
        if(mode=="--serve")require(getline(cin,line) && line=="verified");
        llama_backend_init();
        auto p=llama_model_default_params();
        p.n_gpu_layers=mode=="--serve" ? 999 : 0;
        p.no_alloc=mode=="--inspect";
        if (p.no_alloc) p.load_mode=LLAMA_LOAD_MODE_NONE;
        p.vocab_only=mode=="--count";
        unique_ptr<llama_model,decltype(&llama_model_free)> model(
            llama_model_load_from_file(argv[2],p),llama_model_free);
        require(bool(model));
        if(mode=="--inspect") {
            send(describe(model.get()));
        } else if(mode=="--count"){
            require(bool(getline(cin,line)));
            send({{"tokens",render(model.get(),json::parse(line)).size()}});
        } else {
            require(mode=="--serve");
            send({{"event","ready"},{"activeBytes",llama_model_size(model.get())},{"device","llama.cpp · Metal"}});
            Decoder decoder(model.get());
            while(getline(cin,line)){
                auto req=json::parse(line);
                if(req.contains("countOnly")){
                    // An idle worker already owns the verified vocabulary. Use
                    // the exact same template as reply without touching its KV.
                    json count=nullptr;
                    try {
                        count=render(model.get(),req.at("countOnly")).size();
                    } catch(const exception &) {
                        // An unrenderable prompt falls back to normal admission.
                    }
                    send({{"event","counted"},{"tokens",count}});
                    continue;
                }
                if(!req.contains("messages")) continue; // Late handoff after the previous completion.
                try {
                    decoder.reply(req);
                } catch(const Handoff &stop) {
                    // Retain read-only weights. No input, KV or sampler crosses callers.
                    decoder.dropContext();
                    send({{"event","yielded"},{"id",req.at("id")},{"cursor",stop.cursor},{"cachedTokens",0}});
                }
            }
        }
        return 0;
    } catch(const exception &) {
        send({{"event","fatal"},{"message","GGUF 模型或对话模板不兼容，请检查权重及缓存精度。"}});
        return 1;
    }
}
