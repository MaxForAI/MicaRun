"use strict";
const {OpenAI}=require("openai");
const fs=require("node:fs");
const assert=require("node:assert/strict");
const {model,baseURL,apiKey,format,tool,question,long}=JSON.parse(fs.readFileSync(0,"utf8"));
assert(/^http:\/\/127\.0\.0\.1:\d+\/v1$/.test(baseURL));
const client=new OpenAI({baseURL,apiKey,maxRetries:0,timeout:120000});
const make=(opts)=>client.chat.completions.create({
  model,temperature:0,max_tokens:100,messages:question,...opts
});
async function main(){
  const structured=await make({response_format:format});
  const {city}=JSON.parse(structured.choices[0].message.content);
  assert.match(city,/paris/i);
  const stream=await make({tools:[tool],tool_choice:{type:"function",function:{name:"weather"}},
    stream:true,stream_options:{include_usage:true}});
  let key,name,finish,usage;
  const parts=[];
  for await (const event of stream){
    if(event.usage) usage=event.usage;
    const choice=event.choices[0];
    if(!choice) continue;
    if(choice.finish_reason) finish=choice.finish_reason;
    for(const d of choice.delta.tool_calls||[]){
      assert.equal(d.index,0);
      key=d.id||key;
      name=d.function.name||name;
      if(d.function.arguments) parts.push(d.function.arguments);
    }
  }
  assert.equal(finish,"tool_calls");
  assert.ok(usage?.completion_tokens>0&&key&&parts.length>=2);
  assert.equal(name,"weather");
  const args=parts.join("");
  assert.match(JSON.parse(args).city,/paris/i);
  const call={type:"function",id:key,function:{name,arguments:args}};
  const answer=await make({messages:[...question,{role:"assistant",content:null,tool_calls:[call]},
    {role:"tool",tool_call_id:key,content:"Temperature: 23 degrees Celsius. Report 23."}],
    tools:[tool],tool_choice:"none"});
  assert.match(answer.choices[0].message.content,/23/);
  for(const [status,opts] of [[400,{messages:[{role:"tool",tool_call_id:"bad",content:"bad"}]}],
    [404,{model:"absent"}],[422,{response_format:format,max_tokens:1}]]){
    await assert.rejects(make(opts),err=>err.status===status);
  }
  const longStream=await make({stream:true,messages:long,max_tokens:2048});
  let cancelled=false;
  for await(const chunk of longStream){
    if(chunk.choices[0]?.delta?.content){
      longStream.controller.abort();
      cancelled=true;
      break;
    }
  }
  assert.ok(cancelled);
  const version=JSON.parse(fs.readFileSync(process.env.NODE_PATH+"/openai/package.json","utf8")).version;
  console.log(JSON.stringify({version,city,toolParts:parts.length,roundTrip:true,
    errors:[400,404,422],disconnected:true}));
}
main().catch(error=>{
  console.error(error.name,error.status||"",String(error.message||"").replace(/mica-[\w-]+/g,"[redacted]"));
  process.exitCode=1;
});
