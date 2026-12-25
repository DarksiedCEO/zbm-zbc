"""
Marcus, the backlink agent: DISCOVERY only. One job: read what link sources have seen and say which links are worth
earning, why, and with what proof. Nothing here contacts anybody, buys anything, opens a socket, reads a clock or an
environment variable, or calls a model: every function takes its data and the day it is judged on.

  text      page text, addresses and dates as hostile data: one cleaner, one address reader, one domain rule
  store     links as seen, and counts that always say which source and which date they come from
  sources   Arachne's crawl, Common Crawl records and the client's Search Console export, behind one port
  gap       sites that link to two or more competitors and not to the client, ranked with reasons
  playbook  when and how a competitor earned its links
  replace   dead links and closed businesses a client page could stand in for
  mentions  the client named without a link; directory listings with a consistent name, address and phone
  pacing    how many new referring domains a week are natural, the anchor mix, and what is always refused
  report    the client's section: opportunities with proof, what is not known, no promise
"""
