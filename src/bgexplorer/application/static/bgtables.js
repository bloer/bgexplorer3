/* Renders the typed cells of the table data endpoints
 * (application/table_data.py) as DOM nodes and typesets the LaTeX in them.
 * Cell text reaches the page only as text nodes, so nothing in the data can
 * inject markup.
 */
/* A page can load this twice (datatable.scripts() and forms.formscripts()),
 * so the module is only built once */
var bgtables = window.bgtables || (function(){
    "use strict";

    /* Escape `text` for use inside an HTML string (the DataTables display
     * render, which is replaced by real nodes in createdCell) */
    function esc(text){
        return String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    /* GET `url` with the query `params` added, parsed as JSON; errors carry
     * the message of the API's error body */
    function fetchJson(url, params){
        const target = new URL(url, window.location.href);
        for(const [key, value] of Object.entries(params || {}))
            if(value !== undefined && value !== null)
                target.searchParams.set(key, value);
        return fetch(target).then(response =>
            response.json().catch(() => ({})).then(data => {
                if(!response.ok)
                    throw new Error((data.error && data.error.message)
                                    || response.statusText);
                return data;
            }));
    }

    function node(tag, className, text){
        const result = document.createElement(tag);
        if(className)
            result.className = className;
        if(text !== undefined)
            result.textContent = text;
        return result;
    }

    // the server only sends these; a second check in case it ever sends more
    function isSafeHref(href){
        return /^(https?:\/\/|\/(?!\/)|#|\?)/i.test(href);
    }

    function partNode(part){
        const linked = part.href && isSafeHref(part.href);
        const result = node(linked ? 'a' : 'span', part.class, part.text);
        if(linked){
            result.href = part.href;
            if(part.external){
                result.target = '_blank';
                result.rel = 'noopener';
            }
        }
        return result;
    }

    function partFragment(part){
        const fragment = document.createDocumentFragment();
        fragment.appendChild(partNode(part));
        if(part.note)
            fragment.appendChild(document.createTextNode(part.note));
        return fragment;
    }

    /* The content of a cell: its parts in their layout, or its text, linked
     * if it has an href, then its badge */
    function cellNode(cell){
        const fragment = document.createDocumentFragment();
        const parts = cell.parts || [];
        if(cell.layout === 'breadcrumb' && parts.length){
            const list = node('ol', 'breadcrumb mb-0 p-0 bg-transparent');
            for(const part of parts){
                const item = node('li', 'breadcrumb-item'
                                  + (part.active ? ' active' : ''));
                item.appendChild(partFragment(part));
                list.appendChild(item);
            }
            fragment.appendChild(list);
        }else if(parts.length){
            parts.forEach((part, i) => {
                if(i && cell.layout === 'lines')
                    fragment.appendChild(document.createElement('br'));
                else if(i)
                    fragment.appendChild(document.createTextNode(
                        cell.layout === 'semicolon' ? '; ' : ' '));
                fragment.appendChild(partFragment(part));
            });
        }else{
            fragment.appendChild(partNode({text: cell.text, href: cell.href}));
        }
        if(cell.note)
            fragment.appendChild(node('small', 'text-secondary ms-1', cell.note));
        if(cell.badge){
            const badge = node('span', 'badge text-bg-secondary ms-1', cell.badge);
            if(cell.badge_title)
                badge.title = cell.badge_title;
            fragment.appendChild(badge);
        }
        return fragment;
    }

    /* The text of a cell as it reads on the page: what the search matches and
     * the CSV export writes (the name, its note and its badge) */
    function cellText(cell){
        return [cell.text, cell.note, cell.badge].filter(Boolean).join(' ');
    }

    function styleCell(td, cell){
        if(cell.class)
            td.className = cell.class;
        if(cell.title)
            td.title = cell.title;
    }

    /* Replace the rows of `tbody` with `rows` (the `data` of a response) */
    function fill(tbody, rows){
        if(window.MathJax && MathJax.typesetClear)
            MathJax.typesetClear([tbody]);
        const fragment = document.createDocumentFragment();
        for(const row of rows){
            const tr = document.createElement('tr');
            if(row.class)
                tr.className = row.class;
            if(row.id)
                tr.dataset.original_id = row.id;
            for(const cell of row.cells){
                const td = document.createElement('td');
                styleCell(td, cell);
                td.appendChild(cellNode(cell));
                tr.appendChild(td);
            }
            fragment.appendChild(tr);
        }
        tbody.replaceChildren(fragment);
    }

    /* Typeset the `\(..\)` in `root` once MathJax is ready. Without MathJax
     * (a page that doesn't load it, or still loading: its own startup
     * typesets the whole page then) this does nothing. Never rejects. */
    let typesetting = Promise.resolve();
    function typeset(root){
        if(!window.MathJax)
            return typesetting;
        typesetting = typesetting
            .then(() => MathJax.startup && MathJax.startup.promise)
            .then(() => MathJax.typesetPromise
                  ? MathJax.typesetPromise([root]) : null)
            .catch(() => {});
        return typesetting;
    }

    const NOTES = 'p.results-table-filtered, p.results-table-error';

    /* Show a `contributions` response in `div`, which holds a table with its
     * headings and an empty tbody */
    function showContributions(div, data){
        div.querySelectorAll(NOTES).forEach(note => note.remove());
        if(data.filtered)
            div.prepend(node('p', 'text-secondary small mb-1 results-table-filtered',
                `Only the ${data.count} of ${data.ntotal} source terms `
                + 'passing the budget filters below.'));
        fill(div.querySelector('tbody'), data.data);
        return typeset(div);
    }

    function contributionsError(div, message){
        div.querySelectorAll(NOTES).forEach(note => note.remove());
        div.querySelector('tbody').replaceChildren();
        div.prepend(node('p', 'results-table-error text-danger', message));
    }

    /* ---- columns declared by the headings ----
     * A heading says which fields of the endpoint it shows and how:
     *   data-field / data-fields  the field paths (comma-separated)
     *   data-render               a renderer of `renderers` (default: text)
     *   data-href, data-note, data-badge   a field for the link / a small note
     *                             / a badge of the name (renderer `link`)
     *   data-sort="yes"           the column can be ordered
     *   data-sort-field           the field a server-side order uses
     *                             (default: the heading's only field)
     * The cells of a row are by field path; a renderer turns the cells of its
     * fields into one cell of the same shape as a server cell, which cellNode
     * draws (so everything is escaped the same way). */
    const NO_CELL = {v: null, text: '', sort: null, href: null};

    function cellOf(row, path){
        return (row.cells && row.cells[path]) || NO_CELL;
    }

    function itemsOf(row, path){
        return cellOf(row, path).items || [];
    }

    function headerSpec(th){
        const data = th.dataset;
        const fields = (data.fields || data.field || '').split(',')
            .map(path => path.trim()).filter(Boolean);
        const spec = {
            fields: fields, render: data.render || 'text',
            href: data.href || null, note: data.note || null,
            badge: data.badge || null, badgeTitle: data.badgeTitle || '',
            sourceName: data.sourceName || null, sortable: data.sort === 'yes',
            sortField: data.sortField
                || (fields.length === 1 ? fields[0] : null)};
        spec.paths = Array.from(new Set(fields.concat(
            [spec.href, spec.note, spec.badge].filter(Boolean))));
        return spec;
    }

    /* One spec per heading of `table`; null for the select-all column */
    function headerSpecs(table){
        return Array.from(table.tHead.rows[0].cells).map(th =>
            th.querySelector('.select-all') ? null : headerSpec(th));
    }

    /* The `fields` a table asks the endpoint for: the union of its headings */
    function tableFields(specs){
        const paths = new Set();
        specs.filter(Boolean).forEach(spec =>
            spec.paths.forEach(path => paths.add(path)));
        return Array.from(paths);
    }

    /* any input on the page with class datatable-query-arg is appended
     * to the ajax query
     */
    function classQueryParams(q='.datatable-query-arg'){
        const elements = Array.from(document.querySelectorAll(q));
        return elements.reduce(function(obj, element){
            if(element.checked || element.type != "checkbox"){
                obj[element.name] = element.value;
            }
            return obj;
        }, {});
    }

    /* A page can register more: bgtables.renderers.mine = (row, spec) => cell */
    const renderers = {
        /* the texts of the fields joined by a space; one field keeps its own
         * cell (quantity sort keys, links); data-href gives the link */
        text: function(row, spec){
            const cells = spec.fields.map(path => cellOf(row, path));
            const href = spec.href ? cellOf(row, spec.href).text || null : null;
            if(cells.length === 1)
                return Object.assign({}, cells[0],
                                     {href: href || cells[0].href});
            const text = cells.map(cell => cell.text).filter(Boolean).join(' ');
            return {v: text, text: text, sort: text.toLowerCase(), href: href};
        },
        /* the name of a document: linked to its page, with a note and a badge */
        link: function(row, spec){
            const cell = renderers.text(row, spec);
            if(!spec.href)
                cell.href = row.url;
            if(spec.note)
                cell.note = cellOf(row, spec.note).text;
            const badge = spec.badge ? cellOf(row, spec.badge).text : '';
            if(badge){
                cell.badge = badge;
                cell.badge_title = spec.badgeTitle + badge;
            }
            return cell;
        },
        quantity: function(row, spec){ return renderers.text(row, spec); },
        number: function(row, spec){ return renderers.text(row, spec); },
        /* the day of a timestamp, the full time as the tooltip */
        date: function(row, spec){
            const cell = renderers.text(row, spec);
            return Object.assign({}, cell,
                                 {text: cell.text.slice(0, 10), title: cell.text});
        },
        /* the elements of one list field, comma-separated */
        list: function(row, spec){
            const text = itemsOf(row, spec.fields[0])
                .map(item => item.text).filter(Boolean).join(', ');
            return {v: text, text: text, sort: text.toLowerCase(), href: null};
        },
        /* the rate of the source `data-source-name` out of the parallel lists
         * sources.name, sources.rate, sources.generated_from */
        sourcerate: function(row, spec){
            const [namePath, ratePath, generatedPath] = spec.fields;
            const index = itemsOf(row, namePath)
                .findIndex(item => item.text === spec.sourceName);
            if(index < 0)
                return NO_CELL;
            const generated = (itemsOf(row, generatedPath)[index] || NO_CELL).text;
            return Object.assign({}, itemsOf(row, ratePath)[index] || NO_CELL,
                {class: generated ? 'emissionrate autosource' : 'emissionrate'});
        },
        /* a publication: its organisation, its label linked to its url, its
         * details; the full reference as the tooltip. Fields, in this order:
         * org, shortlabel, url, details, reference */
        reference: function(row, spec){
            const [org, label, url, details, full] =
                spec.fields.map(path => cellOf(row, path).text);
            const parts = [];
            if(org)
                parts.push({text: org});
            if(label || url)
                parts.push({text: label || url, href: url || null,
                            external: /^https?:/i.test(url || '')});
            if(details)
                parts.push({text: '(' + details + ')'});
            const text = parts.map(part => part.text).join(' ');
            return {v: text, text: text, sort: text.toLowerCase(), href: null,
                    parts: parts, layout: 'inline', title: full || null};
        }
    };

    /* What the bulk bar of datatable.html works on: the table, the ids of the
     * selected rows and their cell text (for the CSV export), however far the
     * table is scrolled */
    const state = {table: null, selected: new Set(), rowTexts: new Map()};

    function updateBar(){
        const bar = document.getElementById('bulk-bar');
        if(!bar)
            return;
        bar.style.visibility = state.selected.size ? 'visible' : 'hidden';
        document.getElementById('bulk-count').textContent =
            state.selected.size + ' selected';
    }

    function tableError(table, xhr, status, error){
        const body = xhr.responseJSON;
        const message = (body && body.error && body.error.message)
            || (xhr.status + ' ' + (error || status));
        const alert = node('div', 'alert alert-danger',
                           'Could not load the table: ' + message);
        // one alert, not one more for every failed draw
        if(table.errorAlert)
            table.errorAlert.remove();
        table.errorAlert = alert;
        table.before(alert);
    }

    /* The request of a table: the fields its headings show, the format of its
     * `data-format` (plain unless it is latex) and, server-side, the paging,
     * search and order (by field, as the endpoint wants; only the first order
     * is sent) */
    function requestParams(table, specs, serverSide){
        const fields = tableFields(specs).join(',');
        const format = table.dataset.format || 'plain';
        return function(params){
            const request = {fields: fields, format: format};
            Object.assign(request, classQueryParams());
            if(!serverSide)
                return request;
            request.draw = params.draw;
            request.start = params.start;
            request.length = params.length;
            request['search[value]'] = params.search.value;
            const order = (params.order || [])[0];
            if(order){
                request['order[0][field]'] = specs[order.column].sortField;
                request['order[0][dir]'] = order.dir;
            }
            return request;
        };
    }

    /* The DataTables columns of `table`: the selection checkbox, then one
     * column per heading, drawn from the cells of its fields */
    function dataColumns(specs, serverSide){
        return specs.map(spec => {
            if(!spec)
                return {data: null, defaultContent: '', orderable: false,
                        searchable: false, className: 'select-checkbox'};
            const renderer = renderers[spec.render];
            if(!renderer)
                throw new Error(`Unknown renderer "${spec.render}"`);
            if(serverSide && spec.sortable && !spec.sortField)
                throw new Error('A server-side column with several fields '
                                + 'needs data-sort-field');
            return {
                data: null, orderable: spec.sortable,
                render: function(data, type, row){
                    const cell = renderer(row, spec);
                    if(type === 'sort' || type === 'type')
                        return cell.sort === null || cell.sort === undefined
                            ? '' : cell.sort;
                    // escaped, or DataTables strips what looks like a tag
                    // from the text it searches (and decodes it afterwards)
                    if(type === 'filter')
                        return esc(cellText(cell));
                    return esc(cell.text);
                },
                createdCell: function(td, data, row){
                    const cell = renderer(row, spec);
                    styleCell(td, cell);
                    td.replaceChildren(cellNode(cell));
                }
            };
        });
    }

    /* Turn `table` (headings only, the first one the select-all checkbox)
     * into a DataTable that gets its rows from the table endpoint `url`.
     * Client-side, all rows are fetched and ordered and searched by their
     * typed `sort` and `text`; server-side the endpoint pages, orders and
     * searches. Rows are selected with Select. */
    function dataTable(table, url, serverSide){
        const specs = headerSpecs(table);
        const rowTexts = row => specs.filter(Boolean).map(spec =>
            cellText(renderers[spec.render](row, spec)));
        const dt = state.table = new DataTable(table, {
            ajax: {url: url, dataSrc: 'data',
                   data: requestParams(table, specs, serverSide),
                   error: (xhr, status, error) =>
                       tableError(table, xhr, status, error)},
            serverSide: serverSide, processing: true,
            columns: dataColumns(specs, serverSide), rowId: 'id',
            createdRow: function(tr, row){
                if(row.class)
                    tr.classList.add(...row.class.split(' '));
                tr.dataset.original_id = row.id;
            },
            scroller: true, deferRender: true, scrollCollapse: false,
            paging: true, scrollY: 'calc(100vh - 245px)',
            select: {style: 'multi', selector: 'td:first-child', info: false}
        });
        // Select only restores the selection of rows still drawn
        dt.on('draw', function(){
            document.querySelectorAll('.select-all')
                .forEach(box => { box.checked = false; });
            dt.rows().every(function(){
                if(state.selected.has(this.id()))
                    this.select();
            });
            if(table.dataset.format === 'latex')
                typeset(table);
        });
        dt.on('select', function(e, api, type, indexes){
            if(type !== 'row')
                return;
            api.rows(indexes).every(function(){
                state.selected.add(this.id());
                state.rowTexts.set(this.id(), rowTexts(this.data()));
            });
            updateBar();
        });
        dt.on('deselect', function(e, api, type, indexes){
            if(type !== 'row')
                return;
            api.rows(indexes).ids().each(function(id){
                state.selected.delete(id);
                state.rowTexts.delete(id);
            });
            updateBar();
        });
        return dt;
    }

    /* The table of a collection as a plain, unattached table for the
     * reference picker: its headings are the `<th>` of the page's
     * `<template id="pickerheads-<collection>">`, its rows come from the
     * collection's table endpoint `url`, drawn with the renderers (so a cell
     * is text, never markup). Each row carries its id as `data-original_id`
     * and each cell its sort key as `data-order`. The caller attaches the
     * table and makes it a DataTable. Rejects with the API's message. */
    function pickerTable(collection, url){
        const heads = document.getElementById('pickerheads-' + collection);
        if(!heads)
            return Promise.reject(new Error(`no headings for ${collection}`));
        const table = heads.content.querySelector('table').cloneNode(true);
        table.className = 'table table-hover table-sm nowrap';
        const specs = headerSpecs(table);
        // DataTables reads `data-render`, `data-sort`.. of a heading as options
        // of its column; they are only for the specs above
        for(const th of table.tHead.rows[0].cells)
            for(const key of Object.keys(th.dataset))
                delete th.dataset[key];
        return fetchJson(url, {fields: tableFields(specs).join(','),
                               format: 'plain'}).then(data => {
            const body = table.appendChild(node('tbody'));
            for(const row of data.data){
                const tr = body.appendChild(node('tr'));
                tr.dataset.original_id = row.id;
                for(const spec of specs){
                    const cell = renderers[spec.render](row, spec);
                    const td = tr.appendChild(node('td'));
                    styleCell(td, cell);
                    if(cell.sort !== null && cell.sort !== undefined)
                        td.dataset.order = cell.sort;
                    td.appendChild(cellNode(cell));
                }
            }
            return table;
        });
    }

    return {esc: esc, fetchJson: fetchJson, cellNode: cellNode,
            cellText: cellText, styleCell: styleCell, fill: fill,
            typeset: typeset, showContributions: showContributions,
            contributionsError: contributionsError,
            dataTable: dataTable, pickerTable: pickerTable,
            state: state, renderers: renderers};
})();
