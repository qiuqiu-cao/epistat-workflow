# -*- coding: utf-8 -*-
"""把文案与图片填进已处理好的学术模板（调用阶段用）

前提：模板已经是「占位版」（标题 / 文本 / 图片 / 图表 占位），不需要再删页或占位化。

用法：
    python fill_template.py 模板.pptx 内容.json 输出.pptx

内容.json 结构：
{
  "school": "北京大学",                  // 可选
  "pages": {
     "1": {"title": "封面主标题", "texts": ["副标题"], "images": []},
     "6": {"title": "研究背景及现状"},
     "7": {"title": "研究背景",
           "texts": ["国内侧重居家社区协同，2025 年覆盖率 52.3%。", "…"],
           "images": ["img/fig1.png", "img/fig2.png"]}
  }
}
"""
import json
import os
import sys
import zipfile

from lxml import etree
from PIL import Image

P = 'http://schemas.openxmlformats.org/presentationml/2006/main'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG_R = 'http://schemas.openxmlformats.org/package/2006/relationships'
IMG_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships/image'
EMU = 9525


def set_paras(sp, lines):
    """把一个文本框改写为若干行（沿用原有字体字号）"""
    txBody = sp.find('{%s}txBody' % P)
    if txBody is None:
        return False
    paras = txBody.findall('{%s}p' % A)
    if not paras:
        return False
    proto = paras[0]
    rPr = None
    runs = proto.findall('{%s}r' % A)
    if runs:
        rPr = runs[0].find('{%s}rPr' % A)
    for p in paras[1:]:
        txBody.remove(p)
    for r in proto.findall('{%s}r' % A):
        proto.remove(r)
    for i, line in enumerate(lines):
        para = proto if i == 0 else etree.SubElement(txBody, '{%s}p' % A)
        r = etree.SubElement(para, '{%s}r' % A)
        if rPr is not None:
            r.append(etree.fromstring(etree.tostring(rPr)))
        t = etree.SubElement(r, '{%s}t' % A)
        t.text = line
    return True






def is_nav_shape(sp):
    xf = sp.find('.//{%s}xfrm' % A)
    if xf is None:
        return False
    off, ext = xf.find('{%s}off' % A), xf.find('{%s}ext' % A)
    if off is None or ext is None:
        return False
    x = int(off.get('x')) // 9525
    y = int(off.get('y')) // 9525
    w = int(ext.get('cx')) // 9525
    h = int(ext.get('cy')) // 9525
    if y < 110 and h <= 80 and x > 300:     # 顶部导航（只认右侧横排的标签）
        return True
    if x < 230 and w <= 210 and h <= 90 and y >= 150:    # 左侧导航（排除页标题）
        return True
    return False

def fit_font(sp, text):
    "按可用宽度缩小字号，避免长标题换行叠字"
    if not text:
        return
    xf = sp.find('.//{%s}xfrm' % A)
    if xf is None:
        return
    ext = xf.find('{%s}ext' % A)
    if ext is None:
        return
    avail = int(ext.get('cx')) // 9525 - 40
    for r in sp.iter('{%s}r' % A):
        rPr = r.find('{%s}rPr' % A)
        if rPr is None:
            continue
        cur = int(rPr.get('sz') or 1800)
        fit = int(avail / max(1, len(text)) * 100)
        if fit < cur:
            rPr.set('sz', str(max(1200, fit)))

def rels_name(part):
    return '%s/_rels/%s.rels' % (os.path.dirname(part), os.path.basename(part))


def fill_image(items, part, sp, img_path, media_idx):
    """把「图片」占位框换成图片填充"""
    name = 'fill%d%s' % (media_idx, os.path.splitext(img_path)[1].lower())
    items['ppt/media/' + name] = open(img_path, 'rb').read()
    ext = os.path.splitext(img_path)[1].lower().lstrip('.')
    ct = items['[Content_Types].xml'].decode('utf-8')
    if ('Extension="%s"' % ext) not in ct:
        ct = ct.replace('</Types>', '<Default Extension="%s" ContentType="image/%s"/></Types>'
                        % (ext, 'jpeg' if ext in ('jpg', 'jpeg') else ext))
        items['[Content_Types].xml'] = ct.encode('utf-8')

    rn = rels_name(part)
    rels = etree.fromstring(items[rn]) if rn in items else etree.fromstring(
        ('<Relationships xmlns="%s"/>' % PKG_R).encode())
    rid = 'rIdFill%d' % media_idx
    rel = etree.SubElement(rels, '{%s}Relationship' % PKG_R)
    rel.set('Id', rid); rel.set('Type', IMG_REL); rel.set('Target', '../media/%s' % name)
    items[rn] = etree.tostring(rels, xml_declaration=True, encoding='UTF-8', standalone=True)

    spPr = sp.find('{%s}spPr' % P)
    if spPr is None:
        return False
    for old in spPr.findall('{%s}solidFill' % A) + spPr.findall('{%s}blipFill' % A):
        spPr.remove(old)
    for ln in spPr.findall('{%s}ln' % A):
        spPr.remove(ln)
    spPr.append(etree.fromstring(
        '<a:blipFill xmlns:a="%s" xmlns:r="%s"><a:blip r:embed="%s"/>'
        '<a:stretch><a:fillRect/></a:stretch></a:blipFill>' % (A, R, rid)))

    # 清空占位文字
    for tx in sp.iter('{%s}t' % A):
        tx.text = ''
    # 保持原占位框几何不变：图片按框裁切填充（不放大、不偏移）
    return True


def fill(tpl, spec, out):
    data = json.load(open(spec, encoding='utf-8'))
    pages = {int(k): v for k, v in data.get('pages', {}).items()}
    school = data.get('school')
    sections = data.get('sections') or []   # NAV_LEN_HINT
    for _s in sections:
        if len(_s) > 6:
            print('提示：导航名「%s」超过 6 字，可能折行，建议精简' % _s)

    with zipfile.ZipFile(tpl) as z:
        items = {n: z.read(n) for n in z.namelist()}

    pres = etree.fromstring(items['ppt/presentation.xml'])
    rels = etree.fromstring(items['ppt/_rels/presentation.xml.rels'])
    m = {r.get('Id'): r.get('Target') for r in rels}
    order = ['ppt/' + m[s.get('{%s}id' % R)].replace('../', '') for s in pres.find('{%s}sldIdLst' % P)]

    media_idx = 0
    for idx, part in enumerate(order, 1):
        if part not in items:
            continue
        conf = pages.get(idx)
        if conf is None:
            continue
        root = etree.fromstring(items[part])
        texts = list(conf.get('texts', []))
        best_title_area = 0
        images = list(conf.get('images', []))
        txt_i = 0

        # 校名
        if school:
            for sp in root.iter('{%s}sp' % P):
                t = ''.join(x.text or '' for x in sp.iter('{%s}t' % A)).strip()
                if t == '学校名称':
                    set_paras(sp, [school])

        is_nav = is_nav_shape

        # 导航栏章节名（若提供了 sections）
        if sections:
            nav_items = []
            for sp in root.iter('{%s}sp' % P):
                if not is_nav(sp):
                    continue
                t = ''.join(x.text or '' for x in sp.iter('{%s}t' % A)).strip()
                if t not in ('标题', '文本'):
                    continue
                xf = sp.find('.//{%s}xfrm' % A)
                off = xf.find('{%s}off' % A) if xf is not None else None
                if off is None:
                    continue
                nav_items.append((int(off.get('x')), int(off.get('y')), sp))
            nav_items.sort(key=lambda v: (v[1], v[0]))   # 顶部按 x、左侧按 y
            # 去掉被校徽遮住的装饰项（左栏顶部 y<250）
            nav_items = [n for n in nav_items if not (n[0] < 260 and n[1] < 250)]
            off_n = int(data.get('nav_offset') or 0)      # 从第几个导航框开始填
            if off_n:
                nav_items = nav_items[off_n:]
            if len(nav_items) > len(sections):
                nav_items = nav_items[:len(sections)]
            for i, (_, _, sp) in enumerate(nav_items):
                if i >= len(sections):
                    continue
                label = sections[i]
                set_paras(sp, [label])
                # 按宽度缩小字号，避免溢出换行
                xf2 = sp.find('.//{%s}xfrm' % A)
                ext2 = xf2.find('{%s}ext' % A) if xf2 is not None else None
                if ext2 is None:
                    continue
                avail = int(ext2.get('cx')) // 9525 - 12
                for r in sp.iter('{%s}r' % A):
                    rPr = r.find('{%s}rPr' % A)
                    if rPr is None:
                        continue
                    cur = int(rPr.get('sz') or 1800)
                    fit = int(avail / max(1, len(label)) * 100)
                    if fit < cur:
                        rPr.set('sz', str(max(800, fit)))

        def _pos(sp):
            xf = sp.find('.//{%s}xfrm' % A)
            if xf is None:
                return (9999, 9999)
            off = xf.find('{%s}off' % A)
            if off is None:
                return (9999, 9999)
            return (int(off.get('y')) // 9525, int(off.get('x')) // 9525)

        def _ty(sp):
            xf = sp.find('.//{%s}xfrm' % A)
            if xf is None:
                return 9999
            off = xf.find('{%s}off' % A)
            return int(off.get('y')) // 9525 if off is not None else 9999

        def _tw(sp):
            xf = sp.find('.//{%s}xfrm' % A)
            if xf is None:
                return 0
            ext = xf.find('{%s}ext' % A)
            return int(ext.get('cx')) // 9525 if ext is not None else 0

        # 1) 先在填正文前识别真正的「标题」占位框，避免后续误抹已填正文
        title_candidates = []
        toc_items = list(conf.get('toc_items') or data.get('toc_items') or [])
        meta_fields = {
            '答辩人': conf.get('author') or data.get('author'),
            '导师': conf.get('advisor') or data.get('advisor'),
            '指导教师': conf.get('advisor') or data.get('advisor'),
            '日期': conf.get('date') or data.get('date'),
            '答辩日期': conf.get('date') or data.get('date'),
            '课题小组': conf.get('group') or data.get('group'),
            '专业': conf.get('major') or data.get('major'),
            '研究方向': conf.get('direction') or data.get('direction'),
        }

        ordered = sorted(list(root.iter('{%s}sp' % P)), key=_pos)
        toc_idx = 0
        for sp in ordered:
            if is_nav(sp):
                continue
            t = ''.join(x.text or '' for x in sp.iter('{%s}t' % A)).strip()
            if not t:
                continue
            # 目录页 01 标题 .. 06 标题
            if toc_items and len(t) >= 3 and t[:2].isdigit() and '标题' in t:
                if toc_idx < len(toc_items):
                    prefix_num = t[:2]
                    val = toc_items[toc_idx]
                    label_txt = val if val[:2].isdigit() else ('%s %s' % (prefix_num, val))
                    set_paras(sp, [label_txt])
                    fit_font(sp, label_txt)
                    toc_idx += 1
                elif conf.get('clear_unused', data.get('clear_unused_placeholders', False)):
                    set_paras(sp, [''])
                continue
            # 封面/尾页表单字段（答辩人：xxx 等）
            matched_meta = False
            for k_meta, v_meta in meta_fields.items():
                if t.startswith(k_meta + '：') or t.startswith(k_meta + ':'):
                    if v_meta:
                        set_paras(sp, ['%s：%s' % (k_meta, v_meta)])
                    elif conf.get('clear_unused', data.get('clear_unused_placeholders', False)) and ('xxx' in t.lower() or t.endswith('：') or t.endswith(':')):
                        set_paras(sp, [''])
                    matched_meta = True
                    break
            if matched_meta:
                continue
            if '这里输入论文题目' in t:
                if conf.get('subtitle') or data.get('thesis_title'):
                    val = conf.get('subtitle') or data.get('thesis_title')
                    set_paras(sp, [val])
                    fit_font(sp, val)
                elif conf.get('clear_unused', data.get('clear_unused_placeholders', False)):
                    set_paras(sp, [''])
                continue
            if t == '标题':
                xf0 = sp.find('.//{%s}xfrm' % A)
                e0 = xf0.find('{%s}ext' % A) if xf0 is not None else None
                area = (int(e0.get('cx')) * int(e0.get('cy'))) if e0 is not None else 0
                title_candidates.append((area, sp))

        # 2) 填充主标题与副标题（仅作用于真正的「标题」占位框）
        if title_candidates and conf.get('title'):
            is_cover_or_end = bool(conf.get('is_cover'))
            if is_cover_or_end:
                # 封面/尾页：面积最大者为主标题，次大者为副标题
                title_candidates.sort(key=lambda v: -v[0])
            else:
                # 内容页：窄框（页标题）优先，再按 y 从上到下
                title_candidates.sort(key=lambda v: (_tw(v[1]) >= 500, _ty(v[1]), -v[0]))
            main_sp = title_candidates[0][1]
            set_paras(main_sp, [conf['title']])
            fit_font(main_sp, conf['title'])
            sub_headings = list(conf.get('subtitles') or ([conf['subtitle']] if conf.get('subtitle') else []))
            for idx_sub, (_, extra_sp) in enumerate(title_candidates[1:]):
                if idx_sub < len(sub_headings):
                    set_paras(extra_sp, [sub_headings[idx_sub]])
                    fit_font(extra_sp, sub_headings[idx_sub])
                elif conf.get('clear_unused', data.get('clear_unused_placeholders', True)):
                    set_paras(extra_sp, [''])

        # 3) 填充正文「文本」与「图片」占位框
        clear_unused = bool(conf.get('clear_unused', data.get('clear_unused_placeholders', False)))
        for sp in ordered:
            if is_nav(sp):
                continue
            t = ''.join(x.text or '' for x in sp.iter('{%s}t' % A)).strip()
            if t == '文本':
                if txt_i < len(texts):
                    val = texts[txt_i]
                    lines_val = val if isinstance(val, list) else str(val).splitlines() or ['']
                    set_paras(sp, lines_val)
                    txt_i += 1
                elif clear_unused:
                    set_paras(sp, [''])
            elif t in ('图片', '图表', '表格', '校徽'):
                if t == '图片' and images:
                    img = images.pop(0)
                    media_idx += 1
                    fill_image(items, part, sp, img, media_idx)
                elif clear_unused:
                    # 隐藏未使用的虚线占位框文字与边框
                    set_paras(sp, [''])
                    spPr = sp.find('{%s}spPr' % P)
                    if spPr is not None:
                        for child in list(spPr):
                            tag = child.tag.split('}')[-1]
                            if tag in ('solidFill', 'ln', 'blipFill'):
                                spPr.remove(child)

        items[part] = etree.tostring(root, xml_declaration=True, encoding='UTF-8', standalone=True)

    # 可选裁剪未选中的模板页（keep_slides 为 1-based 页码顺序列表）
    keep_slides = data.get('keep_slides')
    if keep_slides:
        keep_order = [int(x) for x in keep_slides]
        sldIdLst = pres.find('{%s}sldIdLst' % P)
        sld_elems = list(sldIdLst)
        kept_rids = set()
        for elem in sld_elems:
            sldIdLst.remove(elem)
        for idx_keep in keep_order:
            if 1 <= idx_keep <= len(sld_elems):
                elem = sld_elems[idx_keep - 1]
                sldIdLst.append(elem)
                kept_rids.add(elem.get('{%s}id' % R))
        removed_parts = set()
        for rel in list(rels):
            rid = rel.get('Id')
            tgt = rel.get('Target') or ''
            if 'slides/slide' in tgt and rid not in kept_rids:
                removed_parts.add('ppt/' + tgt.replace('../', '').lstrip('/'))
                rels.remove(rel)
        ct_xml = etree.fromstring(items['[Content_Types].xml'])
        for ov in list(ct_xml):
            pname = (ov.get('PartName') or '').lstrip('/')
            if pname in removed_parts:
                ct_xml.remove(ov)
        for rp in removed_parts:
            items.pop(rp, None)
            items.pop(rels_name(rp), None)
        items['ppt/presentation.xml'] = etree.tostring(pres, xml_declaration=True, encoding='UTF-8', standalone=True)
        items['ppt/_rels/presentation.xml.rels'] = etree.tostring(rels, xml_declaration=True, encoding='UTF-8', standalone=True)
        items['[Content_Types].xml'] = etree.tostring(ct_xml, xml_declaration=True, encoding='UTF-8', standalone=True)

    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as zo:
        for k, b in items.items():
            zo.writestr(k, b)
    return len(keep_slides) if keep_slides else len(pages)


if __name__ == '__main__':
    n = fill(sys.argv[1], sys.argv[2], sys.argv[3])
    print('已填充 %d 页 → %s' % (n, os.path.basename(sys.argv[3])))
