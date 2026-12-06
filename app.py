
import os
import requests

from functools import wraps
from urllib.parse import quote

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    abort
)


# =========================================================
# APPLICATION CONFIGURATION
# =========================================================

app = Flask(__name__)

app.secret_key = os.environ.get(
    'FLASK_SECRET_KEY',
    'change-this-secret-before-deployment'
)

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=os.environ.get('COOKIE_SECURE', 'true').lower() == 'true'
)

API_BASE_URL = os.environ.get(
    'API_BASE_URL',
    'https://web-database.onrender.com'
).rstrip('/')

API_ADMIN_TOKEN = os.environ.get('API_ADMIN_TOKEN', '')
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD', '')

TIMEOUT = (5, 20)


# =========================================================
# API CONNECTION
# =========================================================

def api_request(method, path='/movies', **kwargs):

    headers = kwargs.pop('headers', {})

    if kwargs.pop('admin', False):

        if not API_ADMIN_TOKEN:
            raise RuntimeError(
                'API_ADMIN_TOKEN is not configured on the frontend.'
            )

        headers['X-Admin-Token'] = API_ADMIN_TOKEN

    response = requests.request(
        method,
        f'{API_BASE_URL}{path}',
        headers=headers,
        timeout=TIMEOUT,
        **kwargs
    )

    response.raise_for_status()

    return response.json() if response.content else None


def get_movies(params=None):

    try:

        data = api_request(
            'GET',
            '/movies',
            params=params or {}
        )

        return data if isinstance(data, list) else []

    except (requests.RequestException, ValueError):

        app.logger.exception('Movie API request failed')

        return None


# =========================================================
# MOVIE ORGANIZATION
# =========================================================

def group_key(movie):

    return str(
        movie.get('franchise_id')
        or movie.get('rel')
        or ''
    ).strip()


def movie_categories(movie):

    values = []

    for field in (
        'genre',
        'genres',
        'category',
        'categories',
        'type',
        'media_type'
    ):

        value = movie.get(field)

        if isinstance(value, list):

            values.extend(value)

        elif isinstance(value, str):

            values.extend(
                value.replace('|', ',')
                .replace('/', ',')
                .split(',')
            )

    return sorted(
        {
            str(value).strip()
            for value in values
            if value and str(value).strip()
        },
        key=str.casefold
    )


def movie_matches_query(movie, query):

    if not query:
        return True

    searchable = [
        movie.get('title', ''),
        movie.get('desc', ''),
        movie.get('cast', ''),
        movie.get('genre', ''),
        movie.get('genres', ''),
        movie.get('category', ''),
        movie.get('categories', ''),
        movie.get('type', ''),
        movie.get('media_type', '')
    ]

    searchable_text = ' '.join(
        ' '.join(str(value) for value in item)
        if isinstance(item, list)
        else str(item or '')
        for item in searchable
    ).casefold()

    return query.casefold() in searchable_text


def is_series(movie):

    media = ' '.join(
        str(movie.get(field) or '')
        for field in ('type', 'media_type')
    ).casefold()

    return (
        'series' in media
        or 'tv show' in media
        or 'tv series' in media
        or 'anime' in media
        or bool(movie.get('season_number'))
        or bool(movie.get('episode_number'))
    )


def is_episode(movie):

    media_type = str(
        movie.get('media_type') or ''
    ).casefold()

    return (
        media_type == 'episode'
        or bool(movie.get('season_number'))
        or bool(movie.get('episode_number'))
    )


def related_movies(movie, all_movies):

    movie_id = str(movie.get('id'))

    related_ids = {
        str(value)
        for value in (movie.get('related_ids') or [])
    }

    key = group_key(movie)

    related = []

    for candidate in all_movies:

        candidate_id = str(candidate.get('id'))

        if candidate_id == movie_id:
            continue

        candidate_related = {
            str(value)
            for value in (candidate.get('related_ids') or [])
        }

        same_auto_group = (
            bool(key)
            and group_key(candidate) == key
        )

        manual_link = (
            candidate_id in related_ids
            or movie_id in candidate_related
        )

        if same_auto_group or manual_link:
            related.append(candidate)

    return related


def episode_sort_key(movie):

    def number(value):

        try:
            return int(value or 0)

        except (TypeError, ValueError):
            return 0

    return (
        number(movie.get('season_number')),
        number(movie.get('episode_number')),
        str(movie.get('id', ''))
    )


def catalog_movies(all_movies, query='', category=''):

    groups = {}
    individual = []

    def matches(movie):

        return (
            movie_matches_query(movie, query)
            and (
                not category
                or category.casefold() in {
                    item.casefold()
                    for item in movie_categories(movie)
                }
            )
        )

    for movie in all_movies:

        if is_episode(movie):

            key = group_key(movie) or str(
                movie.get('title') or ''
            ).strip().casefold()

            if key:

                groups.setdefault(
                    key.casefold(),
                    []
                ).append(movie)

            elif matches(movie):

                individual.append(movie)

        elif matches(movie):

            individual.append(movie)

    results = list(individual)

    for episodes in groups.values():

        episodes.sort(key=episode_sort_key)

        if any(matches(episode) for episode in episodes):

            results.append(episodes[0])

    return results


# =========================================================
# ADMIN SECURITY
# =========================================================

def admin_required(view):

    @wraps(view)
    def wrapped(*args, **kwargs):

        if not session.get('admin_logged_in'):

            return redirect(
                url_for(
                    'admin_login',
                    next=request.path
                )
            )

        return view(*args, **kwargs)

    return wrapped


@app.context_processor
def inject_globals():

    return {
        'site_name': 'TVHOME'
    }


# =========================================================
# HOME PAGE
# =========================================================

@app.route('/')
def home():

    all_movies = get_movies()

    if all_movies is None:

        return render_template(
            'home.html',
            movies=[],
            featured=[],
            series=[],
            api_offline=True
        ), 503

    all_movies = sorted(
        all_movies,
        key=lambda m: (
            int(m.get('id', 0))
            if str(m.get('id', '')).isdigit()
            else 0
        ),
        reverse=True
    )

    movies = catalog_movies(all_movies)

    featured = movies[:5]

    series = [
        movie
        for movie in movies
        if is_series(movie)
    ]

    return render_template(
        'home.html',
        movies=movies,
        featured=featured,
        series=series,
        api_offline=False
    )


# =========================================================
# SEARCH
# =========================================================

@app.route('/search')
def search():

    query = request.args.get('q', '').strip()

    selected_category = request.args.get(
        'category',
        ''
    ).strip()

    all_movies = get_movies()

    if all_movies is None:

        return render_template(
            'search.html',
            movies=[],
            query=query,
            categories=[],
            selected_category=selected_category,
            api_offline=True
        )

    categories = sorted(
        {
            category
            for movie in all_movies
            for category in movie_categories(movie)
        },
        key=str.casefold
    )

    movies = catalog_movies(
        all_movies,
        query=query,
        category=selected_category
    )

    return render_template(
        'search.html',
        movies=movies,
        query=query,
        categories=categories,
        selected_category=selected_category,
        api_offline=False
    )


# =========================================================
# MOVIE DETAILS AND EPISODE PLAYBACK
# =========================================================

@app.route('/movie/<movie_id>')
def movie_detail(movie_id):

    movies = get_movies()

    if movies is None:

        return render_template(
            'error.html',
            message='The movie service is temporarily unavailable.'
        ), 503

    movie = next(
        (
            m for m in movies
            if str(m.get('id')) == str(movie_id)
        ),
        None
    )

    if not movie:
        abort(404)

    play_episode = (
        request.args.get('play') == '1'
    )

    # Display the series episode list.
    # Playback is opened only when ?play=1 is requested.

    if is_episode(movie) and not play_episode:

        target_key = str(
            group_key(movie)
            or movie.get('title')
            or ''
        ).strip().casefold()

        episodes = []

        for item in movies:

            if not is_episode(item):
                continue

            item_key = str(
                group_key(item)
                or item.get('title')
                or ''
            ).strip().casefold()

            if item_key == target_key:

                episodes.append(item)

        episodes.sort(
            key=episode_sort_key
        )

        episodes_by_season = {}

        for episode in episodes:

            season = str(
                episode.get('season_number') or 1
            )

            episodes_by_season.setdefault(
                season,
                []
            ).append(episode)

        # Sort seasons numerically.

        episodes_by_season = dict(
            sorted(
                episodes_by_season.items(),
                key=lambda pair: (
                    int(pair[0])
                    if str(pair[0]).isdigit()
                    else 0,
                    str(pair[0])
                )
            )
        )

        # Sort episodes within each season.

        for season_episodes in episodes_by_season.values():

            season_episodes.sort(
                key=episode_sort_key
            )

        return render_template(
            'movie.html',
            movie=movie,
            related=[],
            episodes_by_season=episodes_by_season,
            series_page=True
        )

    related = related_movies(
        movie,
        movies
    )

    return render_template(
        'movie.html',
        movie=movie,
        related=related,
        episodes_by_season={},
        series_page=False
    )


# =========================================================
# COLLECTIONS
# =========================================================

@app.route('/collection/<path:collection_id>')
def collection(collection_id):

    movies = get_movies()

    if movies is None:

        return render_template(
            'error.html',
            message='The movie service is temporarily unavailable.'
        ), 503

    selected = next(
        (
            m for m in movies
            if str(m.get('id')) == collection_id
        ),
        None
    )

    if selected:

        members = [
            selected
        ] + related_movies(
            selected,
            movies
        )

        title = (
            selected.get('franchise_id')
            or selected.get('rel')
            or selected.get('title', 'Related titles')
        )

    else:

        members = [
            m for m in movies
            if group_key(m) == collection_id
        ]

        title = collection_id

    ids = {
        str(m.get('id'))
        for m in members
    }

    for movie in movies:

        if (
            ids.intersection(
                str(v)
                for v in (movie.get('related_ids') or [])
            )
            and str(movie.get('id')) not in ids
        ):

            members.append(movie)

            ids.add(
                str(movie.get('id'))
            )

    return render_template(
        'collection.html',
        movies=members,
        title=title
    )


# =========================================================
# ADMIN LOGIN
# =========================================================

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():

    if request.method == 'POST':

        if (
            ADMIN_PASSWORD
            and request.form.get('password', '') == ADMIN_PASSWORD
        ):

            session['admin_logged_in'] = True

            flash(
                'Welcome back. You are signed in.',
                'success'
            )

            next_url = request.args.get('next', '')

            if (
                next_url.startswith('/')
                and not next_url.startswith('//')
            ):
                return redirect(next_url)

            return redirect(
                url_for('admin_dashboard')
            )

        flash(
            'The password was not accepted.',
            'error'
        )

    return render_template(
        'admin_login.html'
    )


@app.route('/admin/logout')
def admin_logout():

    session.clear()

    flash(
        'You have been signed out.',
        'success'
    )

    return redirect(
        url_for('home')
    )


# =========================================================
# ADMIN DASHBOARD
# =========================================================

@app.route('/admin')
@admin_required
def admin_dashboard():

    movies = get_movies()

    if movies is None:

        flash(
            'Could not connect to the movie API.',
            'error'
        )

        movies = []

    return render_template(
        'admin_dashboard.html',
        movies=movies
    )


# =========================================================
# MOVIE FORM DATA
# =========================================================

def form_payload():

    related_ids = [
        value
        for value in request.form.getlist('related_ids')
        if value
    ]

    server_names = request.form.getlist(
        'server_names'
    )

    server_urls = request.form.getlist(
        'server_urls'
    )

    servers = []

    for name, url in zip(
        server_names,
        server_urls
    ):

        name = name.strip()
        url = url.strip()

        if name and url:

            servers.append({
                'name': name,
                'url': url
            })

    return {
        'title': request.form.get('title', '').strip(),

        'img': request.form.get('img', '').strip(),

        'desc': request.form.get('desc', '').strip(),

        'cast': request.form.get('cast', '').strip(),

        'url': servers[0]['url'] if servers else '',

        'servers': servers,

        'type': request.form.get('type', '').strip(),

        'media_type': request.form.get('media_type', '').strip(),

        'rel': request.form.get('rel', '').strip(),

        'franchise_id': request.form.get('franchise_id', '').strip(),

        'release_year': request.form.get('release_year', '').strip(),

        'season_number': request.form.get('season_number', '').strip(),

        'episode_number': request.form.get('episode_number', '').strip(),

        'related_ids': related_ids
    }


# =========================================================
# ADD MOVIE OR SERIES
# =========================================================

@app.route('/admin/movie/new', methods=['GET', 'POST'])
@admin_required
def admin_new_movie():

    movies = get_movies() or []

    if request.method == 'POST':

        try:

            payload = form_payload()

            api_request(
                'POST',
                '/movies',
                json=payload,
                admin=True
            )

            flash(
                'The title was added successfully.',
                'success'
            )

            return redirect(
                url_for('admin_dashboard')
            )

        except (
            requests.RequestException,
            RuntimeError,
            ValueError
        ) as exc:

            response = getattr(
                exc,
                'response',
                None
            )

            flash(
                f'Could not add title: '
                f'{response.text if response is not None else str(exc)}',
                'error'
            )

    return render_template(
        'admin_movie_form.html',
        movie={},
        movies=movies,
        page_title='Add a title'
    )


# =========================================================
# EDIT MOVIE OR SERIES
# =========================================================

@app.route('/admin/movie/<movie_id>/edit', methods=['GET', 'POST'])
@admin_required
def admin_edit_movie(movie_id):

    movies = get_movies() or []

    movie = next(
        (
            m for m in movies
            if str(m.get('id')) == str(movie_id)
        ),
        None
    )

    if not movie:
        abort(404)

    if request.method == 'POST':

        try:

            api_request(
                'PUT',
                f'/movies/{quote(str(movie_id), safe="")}',
                json=form_payload(),
                admin=True
            )

            flash(
                'Your changes have been saved.',
                'success'
            )

            return redirect(
                url_for('admin_dashboard')
            )

        except (
            requests.RequestException,
            RuntimeError,
            ValueError
        ) as exc:

            response = getattr(
                exc,
                'response',
                None
            )

            flash(
                f'Could not save changes: '
                f'{response.text if response is not None else str(exc)}',
                'error'
            )

    return render_template(
        'admin_movie_form.html',
        movie=movie,
        movies=movies,
        page_title='Edit title'
    )


# =========================================================
# BULK DELETE
# =========================================================

@app.route('/admin/movies/bulk-delete', methods=['POST'])
@admin_required
def admin_bulk_delete():

    movie_ids = list(
        dict.fromkeys(
            request.form.getlist('movie_ids')
        )
    )

    if not movie_ids:

        flash(
            'Please select at least one title.',
            'error'
        )

        return redirect(
            url_for('admin_dashboard')
        )

    movies = get_movies()

    if movies is None:

        flash(
            'Could not retrieve the current movie list. Nothing was deleted.',
            'error'
        )

        return redirect(
            url_for('admin_dashboard')
        )

    existing_ids = {
        str(movie.get('id'))
        for movie in movies
        if movie.get('id') is not None
    }

    valid_ids = [
        movie_id
        for movie_id in movie_ids
        if movie_id in existing_ids
    ]

    skipped = len(movie_ids) - len(valid_ids)

    deleted = 0
    failed = 0

    for movie_id in valid_ids:

        try:

            api_request(
                'DELETE',
                f'/movies/{quote(str(movie_id), safe="")}',
                admin=True
            )

            deleted += 1

        except (
            requests.RequestException,
            RuntimeError
        ):

            app.logger.exception(
                'Could not delete movie ID %s',
                movie_id
            )

            failed += 1

    if deleted:

        flash(
            f'Successfully deleted {deleted} title(s).',
            'success'
        )

    if skipped:

        flash(
            f'Skipped {skipped} title(s) that no longer exist.',
            'error'
        )

    if failed:

        flash(
            f'Could not delete {failed} title(s).',
            'error'
        )

    if not deleted and not skipped and not failed:

        flash(
            'No titles were deleted.',
            'error'
        )

    return redirect(
        url_for('admin_dashboard')
    )


# =========================================================
# DELETE ONE MOVIE
# =========================================================

@app.route('/admin/movie/<movie_id>/delete', methods=['POST'])
@admin_required
def admin_delete_movie(movie_id):

    try:

        api_request(
            'DELETE',
            f'/movies/{quote(str(movie_id), safe="")}',
            admin=True
        )

        flash(
            'The title was deleted.',
            'success'
        )

    except (
        requests.RequestException,
        RuntimeError
    ) as exc:

        response = getattr(
            exc,
            'response',
            None
        )

        flash(
            f'Could not delete title: '
            f'{response.text if response is not None else str(exc)}',
            'error'
        )

    return redirect(
        url_for('admin_dashboard')
    )


# =========================================================
# ERROR HANDLERS
# =========================================================

@app.errorhandler(404)
def not_found(_error):

    return render_template(
        'error.html',
        message='We could not find that page.'
    ), 404


# =========================================================
# APPLICATION START
# =========================================================

if __name__ == '__main__':

    app.run(
        host='0.0.0.0',
        port=int(os.environ.get('PORT', 5000)),
        debug=False
    )
