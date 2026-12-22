These reports come from a SYNTHETIC random walk with modelled option prices and rule-derived contracts:
  python -m algo.research {qa,windows,stage1,stage2 --window validation --stress,sensitivity,stability,test ...} --synthetic 900
They show the format and the workflow only. The numbers say nothing about the real market.
The test was run with --accept-unverified-reference, which every report from that run states in its header.
