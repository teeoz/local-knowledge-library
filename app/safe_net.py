"""Public HTTP capture with bounded responses, explicit redirects and no ambient session."""
import ipaddress
import socket
import urllib.parse
import requests

def validate(url,ipv4_only=False):
    u=urllib.parse.urlsplit(url)
    if u.scheme!='https' or not u.hostname or u.username or u.password or u.port not in (None,443):raise ValueError('只读取 HTTPS 公共资源')
    try:ips={a[4][0] for a in socket.getaddrinfo(u.hostname,443,family=socket.AF_INET if ipv4_only else socket.AF_UNSPEC,type=socket.SOCK_STREAM)}
    except socket.gaierror:raise RuntimeError('NETWORK：无法解析网站地址') from None
    if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):raise ValueError('不能读取内网或本机网络地址')
    return url

def fetch(url,limit=10*1024*1024,referer=None,user_agent=None):
    with requests.Session() as session:
        session.trust_env=False
        headers={'User-Agent':user_agent or 'Mozilla/5.0'}
        if referer:headers['Referer']=referer
        for _ in range(6):
            validate(url)
            with session.get(url,headers=headers,timeout=(10,30),allow_redirects=False,stream=True) as response:
                if response.status_code in (301,302,303,307,308):
                    url=urllib.parse.urljoin(url,response.headers.get('Location',''));continue
                if response.status_code in (401,403,429):raise RuntimeError('ACCESS_REQUIRED：网站要求登录、验证或限制访问')
                if response.status_code>=400:raise RuntimeError('NETWORK：原网站返回 HTTP '+str(response.status_code))
                body=bytearray()
                for chunk in response.iter_content(65536):
                    body.extend(chunk)
                    if len(body)>limit:raise RuntimeError('SIZE_LIMIT：资源超过本次归档大小限制')
                return bytes(body),response.headers.get('Content-Type',''),url
    raise RuntimeError('NETWORK：网站重定向次数过多')
