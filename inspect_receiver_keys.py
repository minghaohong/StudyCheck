import json

path='/srv/studycheck/runtime/config/receiver.json'
with open(path,encoding='utf-8') as stream:
    config=json.load(stream)
print('keys', sorted(config))
