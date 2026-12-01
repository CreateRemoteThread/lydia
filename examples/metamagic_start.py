#!/usr/bin/env python3

agentObj = None

def _load_pytool(agent):
  global agentObj
  agentObj = agent

def start():
  global agentObj
  print("called start")
  print(agentObj.req_loop("hello"))
