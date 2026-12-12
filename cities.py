"""Offline city centres (lat, lng) so 'near me' works without any map service."""
CITIES = {"hyderabad":(17.385,78.487),"secunderabad":(17.440,78.498),"pune":(18.520,73.857),"mumbai":(19.076,72.878),"delhi":(28.614,77.209),
"bengaluru":(12.972,77.595),"bangalore":(12.972,77.595),"chennai":(13.083,80.271),"kolkata":(22.573,88.364),"ahmedabad":(23.023,72.571),"jaipur":(26.912,75.787),
"lucknow":(26.847,80.946),"kanpur":(26.450,80.332),"nagpur":(21.146,79.088),"indore":(22.720,75.858),"bhopal":(23.260,77.413),"patna":(25.594,85.138),
"vijayawada":(16.506,80.648),"visakhapatnam":(17.687,83.219),"guntur":(16.307,80.437),"warangal":(17.969,79.594),"nizamabad":(18.673,78.094),
"karimnagar":(18.439,79.129),"khammam":(17.247,80.151),"nellore":(14.443,79.987),"tirupati":(13.629,79.419),"kurnool":(15.828,78.037),
"coimbatore":(11.017,76.956),"madurai":(9.925,78.120),"thanjavur":(10.787,79.138),"salem":(11.664,78.146),"trichy":(10.790,78.705),
"kochi":(9.931,76.267),"thiruvananthapuram":(8.524,76.937),"mysuru":(12.296,76.639),"hubballi":(15.365,75.124),"mangaluru":(12.914,74.856),
"surat":(21.170,72.831),"vadodara":(22.307,73.181),"rajkot":(22.304,70.802),"ludhiana":(30.901,75.857),"amritsar":(31.634,74.872),
"chandigarh":(30.733,76.779),"gurugram":(28.459,77.027),"noida":(28.536,77.391),"agra":(27.177,78.008),"varanasi":(25.318,82.974),
"ranchi":(23.344,85.310),"raipur":(21.251,81.630),"bhubaneswar":(20.296,85.825),"cuttack":(20.463,85.883),"guwahati":(26.145,91.736),
"dehradun":(30.317,78.032),"jodhpur":(26.239,73.024),"udaipur":(24.585,73.713),"nashik":(19.998,73.790),"aurangabad":(19.876,75.343),
"kolhapur":(16.705,74.243),"solapur":(17.660,75.906),"siliguri":(26.727,88.395),"burdwan":(23.232,87.861)}

def city_xy(name):
    if not name: return None
    key = str(name).lower().split(",")[0].strip()
    return CITIES.get(key)
