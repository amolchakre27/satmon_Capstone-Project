CREATE CONSTRAINT module_key IF NOT EXISTS FOR (m:Module) REQUIRE m.key IS UNIQUE;
CREATE CONSTRAINT satellite_id IF NOT EXISTS FOR (s:Satellite) REQUIRE s.id IS UNIQUE;
CREATE CONSTRAINT failure_id IF NOT EXISTS FOR (f:FailureEvent) REQUIRE f.id IS UNIQUE;

UNWIND ['SAT-1','SAT-2','SAT-3'] AS sat
MERGE (s:Satellite {id: sat})
WITH s, sat
UNWIND [['power',['bat-1','bus-v']], ['thermal',['temp-1']], ['comms',['rssi-1']],
        ['payload',['rad-1']], ['obc',[]]] AS spec
MERGE (m:Module {key: sat + '/' + spec[0]}) SET m.id = spec[0]
MERGE (s)-[:HAS_MODULE]->(m)
FOREACH (sid IN spec[1] |
  MERGE (x:Sensor {key: sat + '/' + sid}) SET x.id = sid
  MERGE (m)-[:HAS_SENSOR]->(x));

UNWIND ['SAT-1','SAT-2','SAT-3'] AS sat
UNWIND [['thermal','power'], ['obc','power'], ['obc','thermal'], ['comms','power'],
        ['comms','obc'], ['payload','power'], ['payload','obc']] AS dep
MATCH (a:Module {key: sat + '/' + dep[0]}), (b:Module {key: sat + '/' + dep[1]})
MERGE (a)-[:DEPENDS_ON]->(b);
