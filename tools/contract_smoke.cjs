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
async function textEndpoints(){
  const input=[{role:"user",content:question[0].content.map(p=>({...p,type:"input_text"}))}];
  const options={model,temperature:0,max_output_tokens:100,store:false};
  const text={format:{type:"json_schema",...format.json_schema}};
  const tools=[{type:"function",...tool.function}];
  const stream=client.responses.stream({...options,input,text});
  const chunks=[];
  for await(const e of stream) if(e.type==="response.output_text.delta") chunks.push(e.delta);
  const final=await stream.finalResponse();
  assert.equal(final.output_text,chunks.join(""));
  assert.match(JSON.parse(final.output_text).city,/paris/i);
  assert.equal(final.status,"completed");
  const calls=client.responses.stream({...options,input,tools,tool_choice:{type:"function",name:"weather"}});
  const deltas=[];
  for await(const e of calls) if(e.type==="response.function_call_arguments.delta") deltas.push(e.delta);
  const call=(await calls.finalResponse()).output[0];
  assert.equal(call.type,"function_call");
  assert.equal(call.name,"weather");
  assert.equal(call.arguments,deltas.join(""));
  assert.ok(deltas.length>=2);
  assert.match(JSON.parse(call.arguments).city,/paris/i);
  const again=await client.responses.create({...options,tools,tool_choice:"none",input:[...input,call,
    {type:"function_call_output",call_id:call.call_id,output:"Temperature: 23 degrees Celsius. Report 23."}]});
  assert.match(again.output_text,/23/);
  for(const [status,opts] of [[400,{store:true}],[404,{model:"absent"}],[422,{text,max_output_tokens:1}]]){
    await assert.rejects(client.responses.create({...options,input,...opts}),err=>err.status===status);
  }
  const longStream=await client.responses.create({model,input:long[0].content,max_output_tokens:2048,stream:true});
  let cancelled=false;
  for await(const e of longStream){
    if(e.type==="response.output_text.delta"){
      longStream.controller.abort();
      cancelled=true;
      break;
    }
  }
  assert.ok(cancelled);
  const vectors=await client.embeddings.create({model,input:["Paris","本机向量","Paris"],encoding_format:"float"});
  assert.equal(vectors.model,model);
  assert.ok(vectors.usage.total_tokens>0);
  const [a,b,c]=vectors.data.map(row=>row.embedding);
  assert.deepEqual(a,c);
  assert.notDeepEqual(a,b);
  assert.ok(a.length>0 && a.length===b.length && Math.abs(Math.hypot(...a)-1)<.0001);
  const encoded=await client.embeddings.create({model,input:"Paris",encoding_format:"base64"});
  assert.deepEqual(Buffer.from(encoded.data[0].embedding,"base64"),Buffer.from(new Float32Array(a).buffer));
  await assert.rejects(client.embeddings.create({model,input:" hello".repeat(600)}),err=>err.status===422);
  return {textParts:chunks.length,toolParts:deltas.length,roundTrip:true,errors:[400,404,422],
    disconnected:true,embeddingDimensions:a.length,sameVector:true};
}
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
  const responses=await textEndpoints();
  console.log(JSON.stringify({version,city,toolParts:parts.length,roundTrip:true,responses,
    errors:[400,404,422],disconnected:true}));
}
main().catch(error=>{
  console.error(error.name,error.status||"",String(error.message||"").replace(/mica-[\w-]+/g,"[redacted]"));
  process.exitCode=1;
});
