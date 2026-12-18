import json

from mini_cluster.endpoints import Endpoints
from tests.integration.demo import OUT, api, cmd, save


def main() -> None:
    # The demo's completed job survives stopping and removing all service containers.
    job = json.loads((OUT / 'failure.json').read_text(encoding='utf-8'))['job']['id']
    before = api(Endpoints.job(job))
    assert before['state'] == 'done'
    cmd('docker', 'compose', 'down')
    cmd('docker', 'compose', 'up', '-d', '--wait')
    after = api(Endpoints.job(job))
    assert before == after
    save('persistence.json', dict(before=before, after=after))
    print('PASS: identical job and result after down/up')


if __name__ == '__main__':
    main()
