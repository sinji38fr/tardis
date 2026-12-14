const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function browser() {
  const elements = new Map();
  const element = selector => {
    if (!elements.has(selector)) elements.set(selector, {
      content:'/tardis',innerHTML:'',textContent:'',hidden:false,disabled:false,
      addEventListener(){},insertAdjacentHTML(position,html){this.innerHTML += html;}
    });
    return elements.get(selector);
  };
  const context = vm.createContext({document:{querySelector:element,querySelectorAll:() => [],addEventListener(){}},
    fetch:() => new Promise(() => {}),setInterval(){},setTimeout,clearTimeout,AbortController,URLSearchParams,Intl});
  vm.runInContext(fs.readFileSync(require.resolve('../app/static/app.js'),'utf8'),context);
  return {context,element};
}
const mount = {root:'/backups/tardis',mount:{source:'192.0.2.1:/mnt/sda2',filesystem:'nfs',nfs_version:'3',mountpoint:'/backups',read_only:true},usage:null};
const file = name => ({name,path:name,kind:'file',bytes:10,permissions:'-rw-------',uid:10001,gid:10001,modified_at:'2026-12-14T19:00:00Z'});
const response = data => ({ok:true,status:200,json:async () => data});

test('afficher le montage NFS et les noms sans exécuter de HTML, en lecture seule',async () => {
  const {context,element} = browser();
  context.fetch = async (url,options) => {
    assert.equal(options.method,undefined);
    return response(url.endsWith('/storage') ? mount : {path:'',entries:[file('<img src=x onerror=alert(1)>')],next_after:null});
  };
  await vm.runInContext('loadStorage()',context);
  assert.match(element('#storage-mount').innerHTML,/192\.0\.2\.1:\/mnt\/sda2/);
  assert.match(element('#storage-mount').innerHTML,/version 3/);
  assert.match(element('#storage-files').innerHTML,/&lt;img/);
  assert.doesNotMatch(element('#storage-files').innerHTML,/<img|download|data-delete/);
});

test('charger la page suivante avec son curseur puis naviguer vers un autre dossier',async () => {
  const {context,element} = browser();
  const calls = [];
  context.fetch = async url => {
    calls.push(url);
    if(url.endsWith('/storage'))return response(mount);
    const query = new URL(url,'http://test').searchParams;
    const more = query.has('after');
    return response({path:query.get('path'),entries:[file(more ? 'B' : 'A')],next_after:more ? null : 'A'});
  };
  await vm.runInContext('loadStorage()',context);
  await vm.runInContext('loadStorage("",true)',context);
  assert.match(calls.at(-1),/after=A/);
  assert.match(element('#storage-files').innerHTML,/>A</);
  assert.match(element('#storage-files').innerHTML,/>B</);
  await vm.runInContext('loadStorage("snapshots")',context);
  assert.doesNotMatch(calls.at(-1),/after=/);
  assert.match(element('#storage-breadcrumbs').innerHTML,/snapshots/);
});

test('une réponse lente ne remplace jamais le dossier ouvert ensuite',async () => {
  const {context,element} = browser();
  let release,started;
  const began = new Promise(resolve => {started=resolve;});
  context.fetch = async url => {
    if(url.endsWith('/storage'))return response(mount);
    const path = new URL(url,'http://test').searchParams.get('path');
    if(path==='slow') {started();return new Promise(resolve => {release=() => resolve(response({path,entries:[file('OLD')],next_after:null}));});}
    return response({path,entries:[file('NEW')],next_after:null});
  };
  const old = vm.runInContext('loadStorage("slow")',context);
  await began;
  await vm.runInContext('loadStorage("fast")',context);
  release();await old;
  assert.match(element('#storage-files').innerHTML,/>NEW</);
  assert.doesNotMatch(element('#storage-files').innerHTML,/OLD/);
  assert.equal(vm.runInContext('storageBrowser.path',context),'fast');
});
