#!/usr/bin/env python3

import json
import requests
import subprocess
import itertools
import sys
import re
import string
import hashlib
import os
import copy
import random
import core.config
import core.oauth
import core.sandbox
import inspect
from typing import Annotated, get_args, get_origin

SSL_VERIFY = core.config.getenv("SSL_VERIFY","True") == "True"
MAX_RESP_LEN = 1024 * 1024
class Namespace:
  pass

def fn_to_tool_json(fn,tag=None):
    """
    Convert an annotated Python function into an OpenAI Responses API tool schema.
    """
    sig = inspect.signature(fn)

    properties = {}
    required = []

    type_map = {
        str: "string",
        int: "integer",
        float: "number",
        bool: "boolean",
        list: "array",
        dict: "object",
    }

    SKIP_FIRST = False
    # arglist = sig.parameters.items()
    # if tag is not None:
    #   arglist = arglist[1:]
    for name, param in sig.parameters.items():
      if tag is not None and SKIP_FIRST is False:
        SKIP_FIRST = True
        continue
      annotation = param.annotation
      description = ""
      py_type = str
      # Handle Annotated[T, "description"]
      if get_origin(annotation) is Annotated:
        args = get_args(annotation)
        py_type = args[0]
        if len(args) > 1:
          description = args[1]
      else:
        py_type = annotation

      json_type = type_map.get(py_type, "string")

      properties[name] = {
        "type": json_type,
        "description": description,
      }

      if param.default is inspect.Parameter.empty:
        required.append(name)
  
    fn_name = fn.__name__
    if tag is not None:
      fn_name += "-" + tag

    return {
      "type": "function",
      "name": fn_name,
      "description": inspect.getdoc(fn) or "",
      "parameters": {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
      },
    }

class MCPHandlerHttp:
  def send_request(self,method,params={}):
    global SSL_VERIFY
    request_id = next(self._id_counter)
    payload = {
      "jsonrpc":"2.0",
      "id":request_id,
      "method":method,
      "params":params
    }
    resp = self.session.post(self.baseurl,json=payload,headers=self._hdrs,verify=SSL_VERIFY)
    if resp.headers.get("Mcp-Session-Id",None) is not None:
      print("mcp: got mcp-session-id header")
      self._hdrs["Mcp-Session-Id"] = resp.headers.get("Mcp-Session-Id",None)
    res = resp.json()
    if "result" in res.keys():
      return res["result"]
    elif "error" in res.keys():
      return {"content":res["error"]["message"]}
    else:
      return None

  def fn_call(self,name,params):
    r = self.send_request("tools/call",{"name":name,"arguments":params})
    # print(json.dumps(r,indent=2))
    cont = r.get("content")
    if len(cont) == 1 and cont[0]["type"] == "text":
      return cont[0]["text"]
    else:
      return cont

  def __init__(self,url):
    self._id_counter = itertools.count(1)
    self.baseurl = url
    if hasattr(self,"_hdrs") is False:
      self._hdrs = {}
    self.session = requests.Session()
    self.send_request("initialize",
      {
        "protocolVersion":"2024-11-05",
        "capabilities":{},
        "clientInfo":{
          "name":"lydia",
          "version":"-1"
        }
      }
    )
    self.tool_names = []
    r = self.send_request("tools/list")
    # print(r)
    self.tools_json = r.get("tools",[])
    for i in self.tools_json:
      self.tool_names.append(i.get("name"))
      if "inputSchema" in i.keys():
        i["parameters"] = i.pop("inputSchema") # do this once, here, at loading. 
      if "icons" in i.keys():
        # print("mcp: tokenmaxer scum detected. removing icons")
        i.pop("icons")


class MCPHandler3LO(MCPHandlerHttp):
  def send_request(self,method,params={}):
    global SSL_VERIFY
    request_id = next(self._id_counter)
    payload = {
      "jsonrpc":"2.0",
      "id":request_id,
      "method":method,
      "params":params or {}
    }
    event = {}
    resp = self.session.post(self.url,json=payload,headers=self._hdrs,stream=True,verify=SSL_VERIFY)
    # r = self.session.post(self.url,json=payload,headers=self._hdrs,stream=True,verify=SSL_VERIFY)
    if resp.status_code == 401:
      print("mcp: 401, passing to core/oauth")
      self.mcp_auth = core.oauth.OauthImpl(resp.headers.get("WWW-Authenticate"),self.url)
      self._hdrs = self.mcp_auth.get_auth_hdrs()
      self._hdrs["Accept"]="application/json,text/event-stream"
      resp = self.session.post(self.url,json=payload,headers=self._hdrs,verify=SSL_VERIFY,stream=True)
    if resp.headers.get("Mcp-Session-Id",None) is not None:
      print("mcp: got mcp-session-id header")
      self._hdrs["Mcp-Session-Id"] = resp.headers.get("Mcp-Session-Id",None)
    for line in resp.iter_lines(decode_unicode=True):
      if not line:
        continue
      if line.startswith(":"): # comment
        continue
      # print(line)
      field,_,val = line.partition(":")
      if field == "data":
        event["data"] = event.get("data","") + val.strip()
      else:
        event[field] = val
    res = json.loads(event["data"])
    if "result" in res.keys():
      return res["result"]
    elif "error" in res.keys():
      return {"content":res["error"]["message"]}
    else:
      return None

  def __init__(self,url):
    self.url = url
    # self._hdrs = {}
    MCPHandlerHttp.__init__(self,url)

class MCPHandlerSSE(MCPHandlerHttp):
  def send_request(self,method,params={}):
    global SSL_VERIFY
    request_id = next(self._id_counter)
    payload = {
      "jsonrpc":"2.0",
      "id":request_id,
      "method":method,
      "params":params
    }
    resp = self.session.post(self.baseurl,json=payload,headers=self._hdrs,stream=True,verify=SSL_VERIFY)
    if resp.headers.get("Mcp-Session-Id",None) is not None:
      print("mcp: got mcp-session-id header")
      self._hdrs["Mcp-Session-Id"] = resp.headers.get("Mcp-Session-Id",None)
    event = {}
    for line in resp.iter_lines(decode_unicode=True):
      if not line:
        continue
      if line.startswith(":"): # comment
        continue 
      # print(line)
      field,_,val = line.partition(":")
      if field == "data":
        event["data"] = event.get("data","") + val.strip()
      else:
        event[field] = val
    res = json.loads(event["data"])
    if "result" in res.keys():
      return res["result"]
    elif "error" in res.keys():
      return {"content":res["error"]["message"]}
    else:
      return None

  def get_credential(self,url,fn):
    with open(fn,"r") as f:
      for l in f.readlines():
        fileurl,_,bearer = l.rstrip().partition(",")
        # dirty hack: https://github.com/mcpendpoint/ vs https://github.com/mcpendpoint
        if fileurl.strip("/") == url.strip("/"):
          print("mcp: found bearer for '%s' in credfile" % url)
          return bearer
    return None
 
  def __init__(self,url):
    _auth_token = None
    if core.config.getenv("MCP_CREDFILE",None) is not None:
      _auth_token = self.get_credential(url,core.config.getenv("MCP_CREDFILE"))
    if _auth_token is None:
      _auth_token = input("mcp: bearer token for mcp '%s' > " % url).strip()
    self._hdrs = {
      "Authorization":_auth_token,
      "Accept":"application/json,text/event-stream"
    }
    MCPHandlerHttp.__init__(self,url)

class MCPHandlerBuiltins:
  def __init__(self,fn_name):
    print("mcp: loading builtin tool(s) '%s'. caveat emptor..." % fn_name)
    fn_list = fn_name.split(",")
    name = os.path.join(os.path.dirname(os.path.abspath(__file__)), "builtins.py")
    with open(name,"r") as f:
      code = f.read()
    self.ns = Namespace()
    exec(code,self.ns.__dict__)
    out = []
    self.tool_names = []
    self.tools_json = []
    self.pytool_hook = None
    def inFnList(func_name,func_list):
      for f in func_list:
        if func_name.startswith(f):
          return True
      return False
    for i in self.ns.__dict__.keys():
      if callable(self.ns.__dict__[i]) and inspect.isclass(self.ns.__dict__[i]) is False:
        if inFnList(i,fn_list):
          print("mcp: got a callable '%s'" % i)
          self.tool_names.append(i)
          self.tools_json.append(fn_to_tool_json(self.ns.__dict__[i]))

  def fn_call(self,name,fn_args):
    print("mcp: calling pytool '%s'" % name)
    fn_obj = self.ns.__dict__[name]
    respval = fn_obj(**fn_args)
    if respval is None:
      print("mcp: fn_call '%s' did not return" % name)
      sys.exit(0)
    return str(respval)
    
class MCPHandlerPytool:
  def __init__(self,name):
    print("mcp: loading pytool '%s'. caveat emptor..." % name)
    namespace = {}
    with open(name,"r") as f:
      code = f.read()
    self.ns = Namespace()
    exec(code,self.ns.__dict__)
    out = []
    self.tool_names = []
    self.tools_json = []
    self.pytool_hook = None
    for i in self.ns.__dict__.keys():
      if callable(self.ns.__dict__[i]):
        if i == "_load_pytool":
          print("mcp: found _load_pytool")
          self.pytool_hook = self.ns.__dict__[i]
        else:
          if i != "Annotated" and i.startswith("__") is False and inspect.isclass(self.ns.__dict__[i]) is False:
            print("mcp: got a callable '%s'" % i)
            self.tool_names.append(i)
            self.tools_json.append(fn_to_tool_json(self.ns.__dict__[i]))

  def fn_call(self,name,fn_args):
    print("mcp: calling pytool '%s'" % name)
    fn_obj = self.ns.__dict__[name]
    respval = fn_obj(**fn_args)
    return respval

class MCPHandlerStdio:
  def send_request(self,method,params=None):
    request_id = next(self._id_counter)
    payload = {
      "jsonrpc":"2.0",
      "id":request_id,
      "method":method,
      "params":params or {}
    }
    self.proc.stdin.write(json.dumps(payload)+ "\n")
    self.proc.stdin.flush()
    line = self.proc.stdout.readline()
    if not line:
      print("fatal: mcp server unexpectedly died")
      print(self.proc.stderr.read())
      sys.exit(-1)
    else:
      # print(json.loads(line))
      res = json.loads(line)
      if "result" in res.keys():
        return res["result"]
      elif "error" in res.keys():
        return {"content":res["error"]["message"]}
      else:
        return None

  def fn_call(self,name,params):
    r = self.send_request("tools/call",{"name":name,"arguments":params})
    try:
      cont = r.get("content")
    except:
      return "mcp: fn_call returned something odd"
    if len(cont) == 1 and cont[0]["type"] == "text":
      return cont[0]["text"]
    else:
      return cont

  def __init__(self,cmd):
    command = os.path.expanduser(cmd)
    self._id_counter = itertools.count(1)
    self.tool_names = []
    self.proc = subprocess.Popen(command.split(),
      stdin = subprocess.PIPE,
      stdout =subprocess.PIPE,
      stderr = subprocess.PIPE,
      text = True,
      bufsize=1,
    )
    r = self.send_request("initialize",
      {
        "protocolVersion":"2024-11-05",
        "capabilities":{},
        "clientInfo":{
          "name":"lydia",
          "version":"-1"
        }
      }
    )
    # removed: vibe-mcp shits itself with this
    r = self.send_request("tools/list")
    self.tools_json = r.get("tools",[])
    for i in self.tools_json:
      self.tool_names.append(i.get("name"))
      if "inputSchema" in i.keys():
        i["parameters"] = i.pop("inputSchema") # do this once, here, at loading.

class MCPLoader:
  def __init__(self):
    self.mcplist = []
    self.tool_names = []
    self.mcp_alias_table = None
    self.tool_json = None
    self.ns = Namespace() 
    self.prehooks = {}
    self.posthooks = {}
    self.bl_calls = []
    self.fn_names = []
    self.fn_list = {}
    self.fn_json = []
    self.call_hashes = []

  def install_prehooks(self,prehooks_json):
    for k in prehooks_json.keys():
      self.prehooks[k] = prehooks_json[k]

  def install_posthooks(self,posthooks_json):
    for k in posthooks_json.keys():
      self.posthooks[k] = posthooks_json[k]

  def replace_inventory(self,new_json):
    self.tool_json = new_json

  def execute_pytool_hooks(self,agent):
    for m in self.mcplist:
      if hasattr(m,"pytool_hook"):
        if m.pytool_hook is not None:
          m.pytool_hook(agent)

  def load_mcp(self,mcpname_):
    if self.mcp_alias_table is None:
      self.mcp_alias_table = core.config.getenv("MCP_ALIAS",{})
    if mcpname_ in self.mcp_alias_table.keys():
      mcpname = self.mcp_alias_table[mcpname_]
      print("mcp: using '%s' for alias '%s'" % (mcpname,mcpname_))
    else:
      mcpname = mcpname_
    if mcpname.startswith("http"):
      print("mcp: loading http '%s'" % mcpname)
      mcp = MCPHandlerHttp(mcpname)
    elif mcpname.startswith("sse+"):
      print("mcp: loading sse http '%s'" % mcpname)
      mcp = MCPHandlerSSE(mcpname[4:])
    elif mcpname.startswith("3lo+"):
      print("mcp: loading 3lo http '%s'" % mcpname)
      mcp = MCPHandler3LO(mcpname[4:])
    elif mcpname.startswith("builtins:") and len(mcpname) > 10:
      mcp = MCPHandlerBuiltins(mcpname[9:])
    elif mcpname.endswith(".py"):
      if os.path.isfile(mcpname):
        print("mcp: loading '%s' as pytool" % mcpname)
        mcp = MCPHandlerPytool(mcpname)
      else:
        from pathlib import Path
        temp_name = Path.home() / ".lydia" / "skills" / mcpname
        if os.path.isfile(temp_name.resolve()):
          print("mcp: loading '%s' as pytool" % temp_name)
          mcp = MCPHandlerPytool(temp_name)
    else:
      print("mcp: loading stdio '%s'" % mcpname)
      mcp = MCPHandlerStdio(mcpname)
    for t in mcp.tool_names: # dirty hack while i think about namespaces
      if t in self.tool_names:
        print("mcp: conflicting tool name '%s'" % t)
        sys.exit(0)
        break
      else:
        self.tool_names.append(t)
    self.mcplist.append(mcp)

  def load_fn(self,fn):
    print("mcp: loading python function '%s'" % fn.__name__)
    self.fn_names.append(fn.__name__)
    self.fn_list[fn.__name__] = fn
    self.fn_json.append(fn_to_tool_json(fn))

  def blacklist(self,bl_call):
    self.bl_calls.append(bl_call)

  def get_json(self):
    if self.tool_json is not None:
      return self.tool_json
    t = []
    t += self.fn_json
    for mcp in self.mcplist:
      t += mcp.tools_json
    for tool in t:
      tool["type"] = "function"
    t = [obj for obj in t if obj["name"] not in self.bl_calls]
    return t

  def mcp_call(self,fn_name,fn_args):
    print("mcp: mcp_call('%s','%s')" % (fn_name,fn_args))
    call_hash = hash(fn_name + str(fn_args))
    if core.config.getenv("MCP_REJECT_DUPLICATE","True") == "True":
      if call_hash in self.call_hashes:
        cache_break = random.randint(0,10000)
        errmsg = "error: duplicate call rejected, call something else (%x:%d)" % (call_hash,cache_break)
        print(errmsg)
        return errmsg
      else:
        self.call_hashes.append(call_hash)
    if fn_name in self.fn_names:
      print("mcp: found in fn_names, passing to arbitrary function")
      fn_obj = self.fn_list[fn_name]
      return str(fn_obj(**fn_args))
    for mcp in self.mcplist:
      if fn_name in mcp.tool_names:
        print("mcp: found server hosting '%s'" % fn_name)
        call_blocked = None
        def fn_block(arg="mcp: blocked by user-defined hook"):
          nonlocal call_blocked
          call_blocked = arg
        if fn_name in self.prehooks.keys():
          if isinstance(self.prehooks[fn_name],str):
            print("mcp: running prehook ('%s')" % self.prehooks[fn_name])
            exec(self.prehooks[fn_name],locals={"args":fn_args,"block":fn_block},globals=self.ns.__dict__)
          elif callable(self.prehooks[fn_name]):
            print("mcp: running python prehook for '%s'" % fn_name)
            fn = self.prehooks[fn_name]
            call_blocked = fn(**fn_args)
          if call_blocked is not None:
            return call_blocked
        if "*" in self.prehooks.keys():
          if isinstance(self.prehooks["*"],str):
            print("mcp: running global prehook ('%s')" % self.prehooks["*"])
            exec(self.prehooks["*"],locals={"args":fn_args,"block":fn_block},globals=self.ns.__dict__)
          elif callable(self.prehooks["*"]):
            print("mcp: running global python prehook")
            fn = self.prehooks["*"]
            call_blocked = fn(**fn_args)
          if call_blocked is not None:
            return call_blocked
        result = mcp.fn_call(fn_name,fn_args)
        if core.config.getenv("NO_STONE_UNTURNED","False") != "False":
          print("NO_STONE_UNTURNED enabled, MCP returned:")
          print(result)
        if fn_name in self.posthooks.keys():
          if isinstance(self.posthooks[fn_name],str):
            print("mcp: running posthook ('%s')" % self.posthooks[fn_name])
            def output(arg):
              nonlocal result
              result = arg
            exec(self.posthooks[fn_name],globals={"args":fn_args,"output":output})
          elif callable(self.posthooks[fn_name]):
            print("mcp: running python post hook for ('%s')" % fn_name)
            fn = self.posthooks[fn_name]
            result = fn(result)
        if "*" in self.posthooks.keys():
          if isinstance(self.posthooks["*"],str):
            print("mcp: running global posthook ('%s')" % self.posthooks["*"])
            def output(arg):
              nonlocal result
              result = arg
            exec(self.posthooks["*"],globals={"args":fn_args,"output":output}) 
          elif callable(self.posthooks["*"]):
            print("mcp: running python global posthook")
            fn = self.posthooks["*"]
            result = fn(result)
        if result is None:
          print("info: mcp_call returned None / forgot to return")
          return "info: mcp_call returned None / forgot to return"
        if len(result) <= MAX_RESP_LEN:
          return result
        else:
          return "error: output too long (returned %d chars, max %d)" % (len(result),MAX_RESP_LEN)
        break
    print("mcp: could not find '%s'" % fn_name)
    return "error: could not find '%s'" % fn_name

if __name__ == "__main__":
  print("You probably want /r/vibecoding instead")
  # print("start")
  # m = MCPLoader()
  # m.load_mcp("npx -y chrome-devtools-mcp@latest")
  # print(json.dumps(m.get_json(),indent=2))
