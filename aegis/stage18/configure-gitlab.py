#!/usr/bin/env python3
"""Configure one approved GitLab project using a local token file or hidden prompt.

Writes a Kubernetes Secret and ConfigMap. Credentials never appear in command
arguments, stdout, audit messages, or a ConfigMap. No repository is fetched here.
"""
import argparse
import base64
import getpass
import json
from pathlib import Path
import re
import ssl
import subprocess
import sys
import tempfile

from source_intake.provider import load_connectors, SourceError

NAMESPACE = 'kalisec-core'
CONFIG_NAME = 'kalisec-source-connectors'
SECRET_NAME = 'kalisec-source-credentials'


def read_limited(path, maximum):
    with Path(path).open('rb') as handle:
        content = handle.read(maximum + 1)
    if len(content) > maximum:
        raise ValueError('The credential or certificate file exceeds the allowed size.')
    return content


def get_resource(kind, name):
    result = subprocess.run(['kubectl','-n',NAMESPACE,'get',kind,name,
                             '--ignore-not-found','-o','json'],
                            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return json.loads(result.stdout) if result.stdout.strip() else None


def write_data(kind, name, current, values):
    # Pass a serialized object to stdin, never interpolate credentials in a shell.
    if current is None:
        document = {'apiVersion':'v1','kind':kind,
                    'metadata':{'name':name,'namespace':NAMESPACE},'data':values}
        if kind == 'Secret':
            document['type'] = 'Opaque'
        args = ['kubectl','-n',NAMESPACE,'create','-f','-']
    else:
        document = [{'op':'test','path':'/metadata/resourceVersion',
                     'value':current['metadata']['resourceVersion']},
                    {'op':'add','path':'/data','value':values}]
        args = ['kubectl','-n',NAMESPACE,'patch',kind.lower(),name,'--type=json','--patch-file=/dev/stdin']
    subprocess.run(args,input=json.dumps(document).encode(),check=True,
                   stdout=subprocess.PIPE,stderr=subprocess.PIPE)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--id', required=True, help='Stable connector ID, lowercase letters/digits/dashes.')
    parser.add_argument('--label', required=True)
    parser.add_argument('--base-url', required=True, help='Approved HTTPS GitLab base URL.')
    parser.add_argument('--project-id', required=True, type=int)
    parser.add_argument('--token-file', help='Local UTF8 token file; otherwise a hidden prompt is used.')
    parser.add_argument('--ca-file', help='Optional local PEM CA chain for internal GitLab TLS.')
    args = parser.parse_args()
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', args.id):
        raise ValueError('Connector ID must be 1–64 lowercase letters, digits or dashes.')
    core = get_resource('deployment', 'aegis-core')
    if core is None or not any(c.get('name')=='core' and c.get('image')=='localhost/aegis/core:stage18-source-intake-v1'
                              for c in core['spec']['template']['spec']['containers']):
        raise ValueError('Install Stage18 before configuring a connector.')
    old_config = get_resource('configmap', CONFIG_NAME)
    old_secret = get_resource('secret', SECRET_NAME)
    raw_config = (old_config or {}).get('data', {}).get('connectors.json')
    config = json.loads(raw_config) if raw_config else {'schema_version':'kalisec.sources.v1','connectors':[]}
    item = {'id':args.id,'label':args.label,'base_url':args.base_url,
            'project_id':args.project_id,
            'token_file':'/etc/kalisec-source-secrets/'+args.id+'.token',
            'ca_file':'/etc/kalisec-source-secrets/'+args.id+'.ca.pem' if args.ca_file else None}
    if not isinstance(config.get('connectors'), list):
        raise ValueError('Existing connector configuration is invalid; it was not overwritten.')
    for previous in config['connectors']:
        if previous.get('id')==args.id and (
                previous.get('base_url','').rstrip('/')!=args.base_url.rstrip('/')
                or previous.get('project_id')!=args.project_id):
            raise ValueError('This connector ID is already bound to a different GitLab host or project. Use a new connector ID for that repository.')
    config['connectors'] = [c for c in config['connectors'] if c.get('id')!=args.id] + [item]
    # Validate using the same schema as the production provider. This temporary
    # file contains metadata only and is private to the local administrator.
    with tempfile.TemporaryDirectory(prefix='kalisec-source-config-') as temporary:
        path = Path(temporary)/'connectors.json'
        path.write_text(json.dumps(config),encoding='utf-8')
        load_connectors(str(path))
    token_bytes = read_limited(args.token_file,8192) if args.token_file else getpass.getpass('GitLab project access token (hidden): ').encode()
    token = token_bytes.decode('utf-8').strip()
    if not token or len(token)>4096 or any(ord(ch)<33 or ord(ch)>126 for ch in token):
        raise ValueError('The token must be one nonempty printable ASCII value.')
    secret_data = dict((old_secret or {}).get('data', {}))
    secret_data[args.id+'.token'] = base64.b64encode(token.encode()).decode()
    if args.ca_file:
        ca = read_limited(args.ca_file,262144)
        ssl.create_default_context(cadata=ca.decode('ascii'))
        secret_data[args.id+'.ca.pem'] = base64.b64encode(ca).decode()
    elif args.id+'.ca.pem' in secret_data:
        del secret_data[args.id+'.ca.pem']
    write_data('Secret',SECRET_NAME,old_secret,secret_data)
    config_data = dict((old_config or {}).get('data', {}))
    config_data['connectors.json'] = json.dumps(config,indent=2)
    try:
        write_data('ConfigMap',CONFIG_NAME,old_config,config_data)
    except subprocess.CalledProcessError:
        raise ValueError('Credential saved, but connector metadata update conflicted. Re-run after reviewing the current configuration.') from None
    print('GitLab connector saved. Project permissions and network connectivity are checked when a capture is requested.')
    print('Allow Kubernetes projected mounts to refresh, then refresh Source Code in the portal. No Core restart is required.')


if __name__=='__main__':
    try:
        main()
    except (OSError,ValueError,KeyError,TypeError,SourceError,subprocess.CalledProcessError) as error:
        # kubectl errors can include the rejected object. Do not echo stderr or
        # exception command arguments, which could disclose Secret contents.
        print('Connector configuration stopped: '+(str(error) if isinstance(error, ValueError) else type(error).__name__),file=sys.stderr)
        raise SystemExit(1)
