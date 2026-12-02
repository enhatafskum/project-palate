// Isolated acceptance targets only. Library access is read-only.
async function syncPalate({repo,helpers,branch}) {
  if(!["palate-bc-manuel","palate-bc-planlagt"].includes(branch))throw Error("Unknown test target");
  const folder="/Project PALATE/Ordretest-20261202";
  const repository="enhatafskum/project-palate";
  const ids={"bogfoert.json":"libfile_4811a6b2fab48191b1fd96b832b64022",
    "Project_PALATE_Lager.csv":"libfile_1a8bcc600bf8819196e55cf059e5c850",
    "Project_PALATE_Smagninger.csv":"libfile_7d40060633408191a19134e30a1eb226"};
  function quote(x){return "'"+String(x).replaceAll("'","'\\''")+"'";}
  async function shell(cmd){
    let r=await tools.exec_command({cmd,max_output_tokens:80000}), out=r.output;
    while(r.session_id && r.exit_code==null){
      r=await tools.write_stdin({session_id:r.session_id,chars:"",max_output_tokens:80000});out+=r.output;
    }
    if(r.exit_code!==0)throw Error(out.slice(-1200));
    return out.trim();
  }
  async function call(name,args){
    const r=await tools[name](args);
    const a=r.structuredContent?.structuredContent??r.structuredContent??r.content;
    if(r.isError || a.isError || a.status==="error" || a.results?.some(x=>x.status!=="succeeded"))throw Error(JSON.stringify(a).slice(0,500));
    return a;
  }
  const run=(...args)=>shell(args.map(quote).join(" "));
  const git=(...args)=>run("git","-C",repo,...args);
  const temp=await run("mktemp","-d");
  async function read(names){
    const list=await call("mcp__codex_apps__library_list",{library_path:folder+"/"});
    const indices=names.map(n=>{
      const i=list.items.findIndex(x=>x.library_file_id===ids[n] && x.name===n);
      if(i<0)throw Error("Missing pinned file: "+n);return String(i).padStart(3,"0");
    });
    const dest=await run("mktemp","-d",temp+"/read-XXXXXX");
    await shell("cd "+quote(dest)+" && printf %s "+quote(JSON.stringify({result:list,selection:indices.join(""),destination:"files"}))+
      " | python3 "+quote(helpers+"/library_download.py"));
    return dest+"/files"+folder;
  }
  async function remote(name,args){return call("mcp__codex_apps__github_"+name,{repository_full_name:repository,...args});}
  async function publish(bundle,base,paths,message,verifySources){
    const entries=[];
    for(const path of paths){
      if(!["data/lager.csv","data/smagninger.csv","scripts/pqa_snapshot.json"].includes(path))throw Error("Unexpected export path");
      const blob=await remote("create_blob",{content:await run("base64","-w0",bundle+"/"+path),encoding:"base64"});
      entries.push({path,mode:"100644",type:"blob",sha:blob.sha});
    }
    const tree=await remote("create_tree",{base_tree_sha:await git("rev-parse",base+"^{tree}"),tree_elements:entries});
    const candidate="palate-record/"+branch+"-"+base.slice(0,12)+"-"+tree.sha.slice(0,16);
    const checkedRef=await git("ls-remote","origin","refs/heads/"+candidate);
    let sha;
    if(checkedRef){
      sha=checkedRef.split(/\s+/)[0];
      await git("fetch","-q","origin","refs/heads/"+candidate);
      const actual=await git("show","-s","--format=%P %T %s",sha);
      if(actual!==base+" "+tree.sha+" "+message)throw Error("Conflicting candidate branch");
    }else{
      const commit=await remote("create_commit",{parent_sha:base,tree_sha:tree.sha,message});
      sha=commit.sha;
      await remote("create_branch",{branch_name:candidate,sha});
    }
    const checker=repo+"/scripts/order_check_pr.py";
    let number=Number(await run("python3",checker,"--target",branch,"find",candidate));
    if(!number){
      const pr=await remote("create_pull_request",{head:candidate,base:branch,title:message,
        body:"Isoleret ordre med fuldt produktionsskema. PQA skal bestå før opdatering af testmålet."});
      number=pr.number;
    }
    let state;
    for(let attempt=0;attempt<20;attempt++){
      state=await run("python3",checker,"--target",branch,"status",sha,base,String(number));
      if(state==="success")break;
      await new Promise(resolve=>setTimeout(resolve,10000));
    }
    if(state!=="success")throw Error("PQA pending for PR "+number);
    await verifySources();
    await remote("update_ref",{branch_name:branch,expected_sha:base,sha,force:false});
    return {sha,pr:number};
  }

  async function readSources(){
    const dir=await read(Object.keys(ids));
    const marker=JSON.parse(await run("cat",dir+"/bogfoert.json"));
    if(marker.state!=="verified")throw Error("Afventer færdig bogføring");
    if(!Array.isArray(marker.registrations)||!marker.registrations.length||
       marker.registrations.some(id=>typeof id!=="string"||!/^[A-Za-z0-9_-]{1,80}$/.test(id))||
       new Set(marker.registrations).size!==marker.registrations.length)throw Error("Invalid registration IDs");
    for(const name of ["Lager","Smagninger"]){
      const filename="Project_PALATE_"+name+".csv";
      const source=marker.sources[name];
      const path=dir+"/"+filename;
      const version=Number(await run("python3","-c","import os,sys; print(int(os.getxattr(sys.argv[1],'user.library-file-version')))",path));
      if(source.file_id!==ids[filename]||source.version!==version||
         source.blob!==await git("hash-object",path))throw Error("Afventer færdig bogføring: "+name);
    }
    return {dir,marker};
  }
  try{
    const {dir,marker}=await readSources();
    await git("fetch","-q","origin","refs/heads/"+branch);
    const base=await git("rev-parse","FETCH_HEAD");
    if(await git("rev-parse","HEAD")!==base)throw Error("Use a fresh checkout of "+branch);
    const snapshot=JSON.parse(await git("show",base+":scripts/pqa_snapshot.json"));
    async function verifyTarget(sha){
      for(const name of ["Lager","Smagninger"]){
        const file=await remote("fetch_file",{path:"data/"+name.toLowerCase()+".csv",ref:sha});
        if(file.sha!==marker.sources[name].blob)throw Error("Published CSV mismatch: "+name);
      }
      const file=await remote("fetch_file",{path:"scripts/pqa_snapshot.json",ref:sha});
      const receipt=JSON.parse(file.content);
      for(const name of ["Lager","Smagninger"])
        for(const key of ["file_id","version","blob"])
          if(receipt[name][key]!==marker.sources[name][key])throw Error("Published receipt mismatch: "+name);
      if(!(await git("ls-remote","origin","refs/heads/"+branch)).startsWith(sha+"\t"))throw Error("Target moved");
    }
    if(["Lager","Smagninger"].every(n=>["file_id","version","blob"].every(k=>snapshot[n][k]===marker.sources[n][k]))){
      await verifyTarget(base);return {state:"idle",sha:base};
    }
    const bundle=temp+"/bundle";
    const prepared=JSON.parse((await run("python3",repo+"/scripts/pqa_registration.py","--library",dir,"--output",bundle)).split("\n").at(-1));
    if(prepared.base!==base||!prepared.files.length)throw Error("Inconsistent preparation");
    const message="Synkroniser PALATE "+marker.registrations.join(" ");
    const result=await publish(bundle,base,prepared.files,message,async()=>{
      const latest=await readSources();
      if(JSON.stringify(latest.marker)!==JSON.stringify(marker))throw Error("Source receipt changed");
    });
    await verifyTarget(result.sha);
    return {state:"verified",...result,registrations:marker.registrations};
  }finally{await run("rm","-rf",temp);}
}
