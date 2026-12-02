#!/usr/bin/env python3

import core.config

def apply_all(in_data,mutations):
  new_data = in_data
  if isinstance(new_data,str) is False:
    return new_data
  for k in mutations.keys():
    new_data = new_data.replace(k,mutations[k])
  return new_data

def remove_all(in_data,mutations):
  new_data = in_data
  if isinstance(new_data,str) is False:
    return new_data
  for k in mutations.keys():
    new_data = new_data.replace(mutations[k],k)
  return new_data

def apply_makeup(in_data):
  c_list = core.config.getenv("MCP_CHAMELEON",{})
  if len(c_list.keys()) == 0:
    return in_data
  if isinstance(in_data,dict):
    new_data = {} 
    for k in in_data.keys():
      new_data[k] = apply_all(in_data[k],c_list)
    return new_data
  elif isinstance(in_data, str):
    return apply_all(in_data,c_list)
  else:
    raise ValueError("core.chameleon.apply_mutate: incorrect input data type")
    sys.exit(-1)

def remove_makeup(in_data):
  c_list = core.config.getenv("MCP_CHAMELEON",{})
  if len(c_list.keys()) == 0:
    return in_data
  if isinstance(in_data,dict):
    new_data = {} 
    for k in in_data.keys():
      new_data[k] = remove_all(in_data[k],c_list)
    return new_data
  elif isinstance(in_data, str):
    return remove_all(in_data,c_list)
  else:
    raise ValueError("core.chameleon.apply_mutate: incorrect input data type")
    sys.exit(-1)

if __name__ == "__main__":
  print("You probably want /r/vibecoding instead")
